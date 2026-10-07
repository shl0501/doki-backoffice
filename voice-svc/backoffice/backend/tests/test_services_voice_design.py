"""VoiceDesignService — session rules, billing gates, and the two-phase clone record."""

import base64
import copy
import json
from typing import Any

import pytest

from app.api.errors import ApiError
from app.clients.fish import FishError
from app.resources import EMOTION_SCRIPT_SEED_DIR
from app.services.voice_design import (
    FISH_KEY_REJECTED,
    MISSING_KEY_DESIGN,
    ROUNDS_CAP,
    ROUNDS_EXHAUSTED,
    VoiceDesignService,
)

DESIGN_ID = "eeeeeeee-5555-4555-8555-555555555555"
VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
WAV = b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 32
MP3 = b"ID3\x04" + b"\x00" * 32


class FakeDesigns:
    """In-memory ``VoiceDesignsRepository`` with the same SQL guards."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def create(self, row: dict[str, Any]) -> dict[str, Any]:
        self.rows[row["id"]] = {
            **row,
            "status": "open",
            "rounds": 0,
            "candidates": [],
            "selected": None,
            "provider_reference_id": None,
            "baseline_id": None,
        }
        return copy.deepcopy(self.rows[row["id"]])

    async def get(self, design_id: str) -> dict[str, Any] | None:
        row = self.rows.get(design_id)
        return copy.deepcopy(row) if row else None

    async def list(self, **filters: Any) -> list[dict[str, Any]]:
        return [copy.deepcopy(r) for r in self.rows.values()]

    async def append_round(self, design_id: str, *, expected_rounds: int, candidates: Any) -> Any:
        row = self.rows[design_id]
        if row["status"] != "open" or row["rounds"] != expected_rounds:
            return None
        row["rounds"] += 1
        row["candidates"] = row["candidates"] + list(candidates)
        return copy.deepcopy(row)

    async def record_clone(
        self, design_id: str, *, selected: Any, provider_reference_id: str
    ) -> Any:
        row = self.rows[design_id]
        if row["status"] != "open" or row["provider_reference_id"]:
            return None
        row.update(selected=dict(selected), provider_reference_id=provider_reference_id)
        return copy.deepcopy(row)

    async def complete(self, design_id: str, *, voice_id: str, baseline_id: str) -> Any:
        row = self.rows[design_id]
        if row["status"] != "open":
            return None
        row.update(status="cloned", voice_id=voice_id, baseline_id=baseline_id)
        return copy.deepcopy(row)

    async def discard(self, design_id: str) -> Any:
        row = self.rows[design_id]
        if row["status"] != "open" or row["provider_reference_id"]:
            return None
        row["status"] = "discarded"
        return copy.deepcopy(row)


class FakeObjects:
    def __init__(self) -> None:
        self.stored: dict[str, tuple[bytes, str]] = {}

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> dict[str, Any]:
        self.stored[key] = (data, content_type)
        return {"key": key, "bytes": len(data)}

    async def get_bytes(self, key: str) -> bytes:
        return self.stored[key][0]


class FakeLedger:
    def __init__(self, *, fail_create: bool = False) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail_create = fail_create

    async def get_voice(self, voice_id: str) -> Any:
        return {"id": voice_id} if voice_id == VOICE_ID else None

    async def create_voice(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("create_voice", body))
        if self.fail_create:
            self.fail_create = False
            raise ApiError(500, "db down")
        return {"voice": {"id": "new-voice"}, "baseline": {"id": "new-baseline"}}

    async def add_baseline(self, voice_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("add_baseline", (voice_id, body)))
        return {"id": "baseline-2"}


def candidates(*audios: bytes) -> list[dict[str, Any]]:
    return [
        {"audio_base64": base64.b64encode(a).decode(), "text": f"line {i}", "duration_ms": 1200}
        for i, a in enumerate(audios)
    ]


def service(**kwargs: Any) -> tuple[VoiceDesignService, dict[str, Any]]:
    record: dict[str, Any] = {"design": [], "clone": []}

    async def design(**call: Any) -> list[dict[str, Any]]:
        record["design"].append(call)
        return candidates(WAV, MP3)

    async def clone(**call: Any) -> dict[str, Any]:
        record["clone"].append(call)
        return {"reference_id": "fish-ref-1"}

    parts = {
        "designs": FakeDesigns(),
        "ledger": FakeLedger(),
        "objects": FakeObjects(),
        "api_key": "fish-key",
        "design": design,
        "clone": clone,
        "new_id": lambda: DESIGN_ID,
    }
    parts.update(kwargs)
    record["parts"] = parts
    return VoiceDesignService(
        parts["designs"],
        parts["ledger"],
        parts["objects"],
        parts["api_key"],
        design=parts["design"],
        clone=parts["clone"],
        new_id=parts["new_id"],
        scripts=parts.get("scripts"),
    ), record


async def test_without_a_key_nothing_is_called_or_written() -> None:
    svc, record = service(api_key=None)
    with pytest.raises(ApiError) as caught:
        await svc.start({"instruction": "밝은 20대 여성"})
    assert (caught.value.status, caught.value.message) == (503, MISSING_KEY_DESIGN)
    assert record["design"] == [] and record["parts"]["designs"].rows == {}


async def test_start_runs_round_one_and_stores_candidates_by_sniffed_type() -> None:
    svc, record = service()
    design = await svc.start({"instruction": "밝은 20대 여성", "seed": 7, "n": 2})

    call = record["design"][0]
    assert (call["instruction"], call["language"], call["n"], call["seed"]) == (
        "밝은 20대 여성",
        "ko",
        2,
        7,
    )
    assert call["reference_text"]  # the Korean script's first line by default
    assert design["rounds"] == 1
    keys = [c["object_key"] for c in design["candidates"]]
    assert keys == [f"voice-designs/{DESIGN_ID}/r1-c0.wav", f"voice-designs/{DESIGN_ID}/r1-c1.mp3"]
    stored = record["parts"]["objects"].stored
    assert stored[keys[0]] == (WAV, "audio/wav")
    assert stored[keys[1]] == (MP3, "audio/mpeg")


async def test_rounds_use_the_next_seed_and_stop_at_the_cap() -> None:
    svc, record = service()
    await svc.start({"instruction": "x", "seed": 10})
    for _ in range(ROUNDS_CAP - 1):
        await svc.add_round(DESIGN_ID)
    assert [c["seed"] for c in record["design"]] == [10, 11, 12]
    with pytest.raises(ApiError) as caught:
        await svc.add_round(DESIGN_ID)
    assert (caught.value.status, caught.value.message) == (409, ROUNDS_EXHAUSTED)
    assert len(record["design"]) == ROUNDS_CAP


async def test_a_fish_refusal_is_502_and_opens_no_round() -> None:
    async def refused(**call: Any) -> Any:
        raise FishError("voice-design 오류 (400 Bad Request)\nbad instruction", status=400)

    svc, record = service(design=refused)
    with pytest.raises(ApiError) as caught:
        await svc.start({"instruction": "x"})
    assert caught.value.status == 502
    assert record["parts"]["designs"].rows[DESIGN_ID]["rounds"] == 0


async def test_start_uses_the_language_preset_when_no_reference_text_is_given() -> None:
    class Scripts:
        async def design_scripts(self, language: str) -> list[str]:
            return [f"{language} 프리셋 첫 줄", "둘째"] if language == "ja" else []

    svc, record = service(scripts=Scripts())
    svc = VoiceDesignService(
        record["parts"]["designs"],
        record["parts"]["ledger"],
        record["parts"]["objects"],
        "fish-key",
        design=record["parts"]["design"],
        clone=record["parts"]["clone"],
        new_id=lambda: DESIGN_ID,
        scripts=Scripts(),
    )
    await svc.start({"instruction": "x", "language": "ja"})
    assert record["design"][0]["reference_text"] == "ja 프리셋 첫 줄"
    # A sentence typed on the screen wins over the preset.
    await svc.start({"instruction": "x", "language": "ja", "reference_text": " 직접 쓴 문장 "})
    assert record["design"][1]["reference_text"] == "직접 쓴 문장"


async def test_clone_into_a_new_voice_records_provenance() -> None:
    svc, record = service()
    await svc.start({"instruction": "밝은 20대 여성", "seed": 3})
    result = await svc.clone(
        DESIGN_ID, {"round": 1, "index": 1, "voice": {"name": "새 성우", "language": "en"}}
    )

    clip = record["clone"][0]["clips"][0]
    assert (clip["data"], clip["content_type"], clip["text"]) == (MP3, "audio/mpeg", "line 1")
    kind, body = record["parts"]["ledger"].calls[0]
    assert kind == "create_voice" and body["name"] == "새 성우"
    # Voice 의 언어는 클론 요청이 정한다 — 디자인 세션의 language(ko, Fish 프롬프트 언어)를
    # 그대로 쓰지 않는다.
    assert body["language"] == "en"
    assert body["baseline"]["provider_reference_id"] == "fish-ref-1"
    assert body["baseline"]["title"] == "디자인 r1 #2"  # a short name, not the instruction
    assert body["baseline"]["provenance"] == {
        "source": "voice_design",
        "design_id": DESIGN_ID,
        "instruction": "밝은 20대 여성",
        "language": "ko",
        "seed": 3,
        "round": 1,
        "index": 1,
    }
    assert result["design"]["status"] == "cloned"
    assert result["design"]["baseline_id"] == "new-baseline"


async def test_clone_into_a_new_voice_defaults_to_the_design_language() -> None:
    svc, record = service()
    await svc.start({"instruction": "x", "language": "en"})
    await svc.clone(DESIGN_ID, {"round": 1, "index": 0, "voice": {"name": "1-en"}})
    kind, body = record["parts"]["ledger"].calls[0]
    # voice.language 를 안 보내면 ko 가 아니라 디자인 세션의 언어다 — en 디자인이 ko 대본으로
    # 돌던 사고(2026-09-26)의 회귀 테스트.
    assert (kind, body["language"]) == ("create_voice", "en")


async def test_hindi_design_preserves_language_reference_and_clone_provenance() -> None:
    text = "आज तुम्हारा दिन कैसा रहा? तुम्हारी आवाज़ सुनकर मन को थोड़ा सुकून मिला।"
    svc, record = service()
    result = await svc.start(
        {"instruction": "स्वाभाविक, गर्मजोशी भरी आवाज़", "language": "hi", "reference_text": text}
    )
    assert result["language"] == "hi"
    assert record["design"][0]["language"] == "hi"
    assert record["design"][0]["reference_text"] == text
    await svc.clone(DESIGN_ID, {"round": 1, "index": 0, "voice": {"name": "test-hi"}})
    kind, body = record["parts"]["ledger"].calls[0]
    assert kind == "create_voice" and body["language"] == "hi"
    assert body["baseline"]["provenance"]["language"] == "hi"


async def test_hindi_design_uses_its_committed_preset_when_reference_is_missing() -> None:
    seed = json.loads((EMOTION_SCRIPT_SEED_DIR / "hi.json").read_text(encoding="utf-8"))

    class Scripts:
        async def design_scripts(self, language: str) -> list[str]:
            assert language == "hi"
            return seed["design"]

    svc, record = service(scripts=Scripts())
    await svc.start({"instruction": "स्वाभाविक आवाज़", "language": "hi"})
    assert record["design"][0]["reference_text"] == seed["design"][0]


async def test_clone_into_the_sessions_voice_adds_a_baseline() -> None:
    svc, record = service()
    await svc.start({"instruction": "x", "voice_id": VOICE_ID})
    result = await svc.clone(DESIGN_ID, {"round": 1, "index": 0})
    kind, (voice_id, body) = record["parts"]["ledger"].calls[0]
    assert (kind, voice_id, body["provider_reference_id"]) == (
        "add_baseline",
        VOICE_ID,
        "fish-ref-1",
    )
    assert result["voice_id"] == VOICE_ID


async def test_a_ledger_failure_after_the_clone_never_clones_twice() -> None:
    svc, record = service(ledger=FakeLedger(fail_create=True))
    await svc.start({"instruction": "x"})
    body = {"round": 1, "index": 0, "voice": {"name": "n"}}
    with pytest.raises(ApiError):
        await svc.clone(DESIGN_ID, body)
    assert record["parts"]["designs"].rows[DESIGN_ID]["provider_reference_id"] == "fish-ref-1"

    result = await svc.clone(DESIGN_ID, body)
    assert len(record["clone"]) == 1
    assert result["design"]["status"] == "cloned"


async def test_clone_needs_a_target_and_a_real_candidate() -> None:
    svc, _ = service()
    await svc.start({"instruction": "x"})
    with pytest.raises(ApiError) as no_target:
        await svc.clone(DESIGN_ID, {"round": 1, "index": 0})
    with pytest.raises(ApiError) as no_candidate:
        await svc.clone(DESIGN_ID, {"round": 2, "index": 0, "voice": {"name": "n"}})
    assert (no_target.value.status, no_candidate.value.status) == (400, 404)


async def test_discard_closes_an_unused_session_only() -> None:
    svc, _ = service()
    await svc.start({"instruction": "x"})
    assert (await svc.discard(DESIGN_ID))["status"] == "discarded"
    with pytest.raises(ApiError) as closed:
        await svc.add_round(DESIGN_ID)
    assert closed.value.status == 409


async def test_start_validates_before_calling_fish() -> None:
    svc, record = service()
    for body in (
        {},
        {"instruction": "x", "n": 9},
        {"instruction": "x", "language": "fr"},
        {"instruction": "x", "voice_id": "bbbbbbbb-2222-4222-8222-222222222222"},
    ):
        with pytest.raises(ApiError):
            await svc.start(body)
    assert record["design"] == []


async def test_a_rejected_fish_key_names_the_setting_not_the_screen_token() -> None:
    async def rejected(**call: Any) -> Any:
        raise FishError(
            'voice-design 오류 (401 Unauthorized)\n{"message":"Invalid Token"}',
            status=401,
            upstream_status=401,
        )

    svc, _ = service(design=rejected)
    with pytest.raises(ApiError) as caught:
        await svc.start({"instruction": "x"})
    assert caught.value.status == 502
    assert FISH_KEY_REJECTED in caught.value.message
    assert "Invalid Token" not in caught.value.message

"""Voice design — describe a voice, hear Fish's candidates, clone one into a baseline.

The screen's way to start a Voice without an existing Fish model. Separate from the pipeline's
Stage 2 voice-design (that one lives in a run's ``state.json`` and never reaches the ledger):

1. ``start`` — validate, open a session row, run round 1 (Fish voice-design, **billed**).
2. ``add_round`` — another round with the next seed, up to ``ROUNDS_CAP`` (**billed**).
   Candidate audio goes to S3 under ``voice-designs/<id>/`` and plays through ``GET /objects``.
3. ``clone`` — the chosen candidate's audio (+ its text) becomes a Fish model (**billed**), then a
   baseline: a new Voice (``voice.name``) or a new baseline of ``voice_id``. Two-phase record: the
   Fish reference id is written to the session **before** the ledger insert, so a retry after a
   ledger failure skips the clone instead of making a second model.
4. ``discard`` — close an open session that never cloned (Fish holds nothing to delete).

Without ``FISH_AUDIO_API_KEY`` every billed call is 503 **before** anything is written or called.
No ffmpeg and no msgpack: cloning uploads the candidate bytes as they came.
"""

import base64
import binascii
import uuid as uuidlib
from typing import Any

from app.api.errors import ApiError
from app.clients.fish import (
    DEFAULT_VOICE_DESIGN_ENDPOINT,
    FishError,
    create_clone_model,
    request_voice_design,
)
from app.db.voice_ledger_rules import required_text, uuid_value
from app.domain.js_values import is_js_object, js_trim, obj_get
from app.resources import VOICE_ASSET_DIR
from app.storage.keys import sniff_audio_content_type, voice_design_candidate_key

ROUNDS_CAP = 3
MAX_CANDIDATES = 4
DEFAULT_CANDIDATES = 4
INSTRUCTION_MAX = 1000
DEFAULT_LANGUAGE = "ko"
LANGUAGES = frozenset({"ko", "ja", "en", "zh", "hi"})
# The pipeline's base script (base.script_file); its first line is Stage 2's reference text too.
DEFAULT_SCRIPT = VOICE_ASSET_DIR / "emotion-coverage-script.txt"

MISSING_KEY_DESIGN = "FISH_AUDIO_API_KEY 가 없어 목소리를 디자인할 수 없습니다."
DESIGN_NOT_FOUND = "voice design not found"
NOT_OPEN = "이 디자인 세션은 이미 닫혔습니다."
ROUNDS_EXHAUSTED = f"디자인은 세션당 {ROUNDS_CAP}라운드까지입니다. 새 세션을 여세요."
ROUND_RACE = "다른 요청이 먼저 이 세션을 바꿨습니다. 새로 고친 뒤 다시 하세요."
CANDIDATE_NOT_FOUND = "그 후보가 이 세션에 없습니다."
VOICE_TARGET_REQUIRED = "voice.name(새 Voice) 또는 이 세션의 voice_id 가 필요합니다."
N_INVALID = f"n 은 1~{MAX_CANDIDATES} 사이 정수입니다."
LANGUAGE_INVALID = f"language 는 {', '.join(sorted(LANGUAGES))} 중 하나입니다."
EMPTY_AUDIO = "voice-design 후보에 오디오가 없습니다."
FISH_KEY_REJECTED = (
    "Fish 가 백오피스 API 의 키를 거절했습니다 — 서버 .env 의 FISH_AUDIO_API_KEY 를 확인하세요"
)


def _default_reference_text(language: str) -> str | None:
    if language != DEFAULT_LANGUAGE:
        return None  # Fish picks a line in that language
    try:
        lines = DEFAULT_SCRIPT.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return next((line.strip() for line in lines if line.strip()), None)


def _fish_failure(error: FishError, action: str) -> ApiError:
    """Fish refused (or was unreachable): 502 with Fish's own sentence.

    A 401/403 is this server's key, not the operator's login — Fish only says "Invalid token", which
    reads like the screen's own token. Name the setting instead.
    """

    status = error.upstream_status or error.status
    if status in (401, 403):
        return ApiError(502, f"{action} 실패: {FISH_KEY_REJECTED} (Fish {status})")
    return ApiError(502, f"{action} 실패: {error.message}")


class VoiceDesignService:
    def __init__(
        self,
        designs: Any,
        ledger: Any,
        objects: Any,
        api_key: str | None = None,
        *,
        design: Any = request_voice_design,
        clone: Any = create_clone_model,
        endpoint: str = DEFAULT_VOICE_DESIGN_ENDPOINT,
        new_id: Any = lambda: str(uuidlib.uuid4()),
        scripts: Any = None,
    ) -> None:
        # Emotion script repository — kind=design rows are the per-language reference presets.
        self._scripts = scripts
        self._designs = designs
        self._ledger = ledger
        self._objects = objects
        self._api_key = api_key
        self._design = design
        self._clone = clone
        self._endpoint = endpoint
        self._new_id = new_id

    async def _preset_reference_text(self, language: str) -> str | None:
        """The first enabled ``kind=design`` preset of the language, else the old file default."""

        if self._scripts is not None:
            presets = await self._scripts.design_scripts(language)
            if presets:
                return presets[0]
        return _default_reference_text(language)

    def _require_key(self) -> None:
        if not self._api_key:
            raise ApiError(503, MISSING_KEY_DESIGN)

    async def _get_open(self, design_id: Any) -> dict[str, Any]:
        row = await self.get(design_id)
        if row["status"] != "open":
            raise ApiError(409, NOT_OPEN)
        return row

    # ── reads ────────────────────────────────────────────────────────────────

    async def get(self, design_id: Any) -> dict[str, Any]:
        row = await self._designs.get(uuid_value(design_id, "design_id"))
        if row is None:
            raise ApiError(404, DESIGN_NOT_FOUND)
        return row

    async def list(self, *, voice_id: Any = None, status: Any = None) -> list[dict[str, Any]]:
        voice = uuid_value(voice_id, "voice_id") if voice_id else None
        if status is not None and status not in ("open", "cloned", "discarded"):
            raise ApiError(400, "status must be open, cloned or discarded")
        return await self._designs.list(voice_id=voice, status=status)

    # ── writes ───────────────────────────────────────────────────────────────

    async def start(self, body: Any) -> dict[str, Any]:
        self._require_key()
        body = body if is_js_object(body) else {}
        instruction = required_text(obj_get(body, "instruction"), "instruction", INSTRUCTION_MAX)
        language = obj_get(body, "language") or DEFAULT_LANGUAGE
        if language not in LANGUAGES:
            raise ApiError(400, LANGUAGE_INVALID)
        n = obj_get(body, "n") if obj_get(body, "n") is not None else DEFAULT_CANDIDATES
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_CANDIDATES:
            raise ApiError(400, N_INVALID)
        reference = obj_get(body, "reference_text")
        reference_text = (
            js_trim(reference)
            if isinstance(reference, str) and js_trim(reference)
            else await self._preset_reference_text(language)
        )
        seed = obj_get(body, "seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            seed = uuidlib.uuid4().int % 1_000_000_000
        voice_id = obj_get(body, "voice_id")
        if voice_id:
            voice_id = uuid_value(voice_id, "voice_id")
            if await self._ledger.get_voice(voice_id) is None:
                raise ApiError(404, "voice not found")
        row = await self._designs.create(
            {
                "id": self._new_id(),
                "voice_id": voice_id or None,
                "instruction": instruction,
                "language": language,
                "reference_text": reference_text,
                "seed": seed,
                "created_by": obj_get(body, "created_by"),
            }
        )
        return await self._run_round(row, n)

    async def add_round(self, design_id: Any, body: Any = None) -> dict[str, Any]:
        self._require_key()
        row = await self._get_open(design_id)
        if row["provider_reference_id"]:
            raise ApiError(409, NOT_OPEN)
        if row["rounds"] >= ROUNDS_CAP:
            raise ApiError(409, ROUNDS_EXHAUSTED)
        n = obj_get(body, "n") if is_js_object(body) and obj_get(body, "n") is not None else None
        if n is None:
            n = DEFAULT_CANDIDATES
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_CANDIDATES:
            raise ApiError(400, N_INVALID)
        return await self._run_round(row, n)

    async def _run_round(self, row: dict[str, Any], n: int) -> dict[str, Any]:
        round_number = row["rounds"] + 1
        try:
            raw = await self._design(
                endpoint=self._endpoint,
                api_key=self._api_key,
                instruction=row["instruction"],
                reference_text=row["reference_text"],
                language=row["language"],
                n=n,
                seed=row["seed"] + round_number - 1,
            )
        except FishError as error:
            raise _fish_failure(error, "voice-design") from error
        candidates = []
        for index, candidate in enumerate(raw[:MAX_CANDIDATES]):
            encoded = obj_get(candidate, "audio_base64")
            try:
                audio = base64.b64decode(encoded or "", validate=False)
            except (binascii.Error, ValueError):
                audio = b""
            if not audio:
                raise ApiError(502, EMPTY_AUDIO)
            content_type = sniff_audio_content_type(audio)
            key = voice_design_candidate_key(row["id"], round_number, index, content_type)
            await self._objects.put_bytes(key, audio, content_type)
            candidates.append(
                {
                    "round": round_number,
                    "index": index,
                    "object_key": key,
                    "content_type": content_type,
                    "bytes": len(audio),
                    "text": obj_get(candidate, "text") or row["reference_text"],
                    "duration_ms": obj_get(candidate, "duration_ms"),
                }
            )
        updated = await self._designs.append_round(
            row["id"], expected_rounds=row["rounds"], candidates=candidates
        )
        if updated is None:
            raise ApiError(409, ROUND_RACE)
        return updated

    async def clone(self, design_id: Any, body: Any) -> dict[str, Any]:
        self._require_key()
        body = body if is_js_object(body) else {}
        row = await self._get_open(design_id)
        voice_body = obj_get(body, "voice")
        new_name = obj_get(voice_body, "name") if is_js_object(voice_body) else None
        if not new_name and not row["voice_id"]:
            raise ApiError(400, VOICE_TARGET_REQUIRED)

        reference_id = row["provider_reference_id"]
        selected = row["selected"]
        if not reference_id:
            wanted = (obj_get(body, "round"), obj_get(body, "index"))
            candidate = next(
                (c for c in row["candidates"] if (c.get("round"), c.get("index")) == wanted), None
            )
            if candidate is None:
                raise ApiError(404, CANDIDATE_NOT_FOUND)
            audio = await self._objects.get_bytes(candidate["object_key"])
            extension = candidate["object_key"].rsplit(".", 1)[-1]
            title = f"vd-{row['id'][:8]}-r{candidate['round']}c{candidate['index']}"
            try:
                model = await self._clone(
                    api_key=self._api_key,
                    title=title,
                    clips=[
                        {
                            "data": audio,
                            "filename": f"candidate.{extension}",
                            "content_type": candidate["content_type"],
                            "text": candidate.get("text"),
                        }
                    ],
                )
            except FishError as error:
                raise _fish_failure(error, "클론 모델 생성") from error
            reference_id = model["reference_id"]
            selected = {"round": candidate["round"], "index": candidate["index"]}
            recorded = await self._designs.record_clone(
                row["id"], selected=selected, provider_reference_id=reference_id
            )
            if recorded is None:
                raise ApiError(409, ROUND_RACE)

        provenance = {
            "source": "voice_design",
            "design_id": row["id"],
            "instruction": row["instruction"],
            "language": row["language"],
            "seed": row["seed"],
            "round": selected["round"],
            "index": selected["index"],
        }
        baseline_body = {
            "provider": "fish",
            "provider_reference_id": reference_id,
            # The baseline's title is its short name; the instruction stays in provenance.
            "title": obj_get(body, "title")
            or f"디자인 r{selected['round']} #{selected['index'] + 1}",
            "provenance": provenance,
        }
        if new_name:
            made = await self._ledger.create_voice(
                {
                    "name": new_name,
                    # Voice 의 언어는 클론 요청(voice.language)이 정한다. 디자인 세션의 language
                    # (Fish 프롬프트 언어)와 다를 수 있다 — JA 로 디자인해 KO 대본 클립으로 클론하는
                    # 흐름. 안 보내면 디자인 언어로 둔다: ko 로 떨어뜨리면 en 디자인이 ko 대본으로
                    # 도는 사고가 난다(2026-09-26, 1-en).
                    "language": obj_get(voice_body, "language") or row["language"],
                    "baseline": baseline_body,
                    "provenance": provenance,
                    "created_by": obj_get(body, "created_by"),
                }
            )
            voice_id, baseline = made["voice"]["id"], made["baseline"]
        else:
            voice_id = row["voice_id"]
            baseline = await self._ledger.add_baseline(
                voice_id, {**baseline_body, "registered_by": obj_get(body, "created_by")}
            )
        done = await self._designs.complete(
            row["id"], voice_id=voice_id, baseline_id=baseline["id"]
        )
        if done is None:
            raise ApiError(409, ROUND_RACE)
        return {"design": done, "voice_id": voice_id, "baseline": baseline}

    async def discard(self, design_id: Any) -> dict[str, Any]:
        row = await self._get_open(design_id)
        if row["provider_reference_id"]:
            # A Fish model exists; finishing the registration is the only way out.
            raise ApiError(409, "클론한 후보가 있어 버릴 수 없습니다. 등록을 마치세요.")
        done = await self._designs.discard(row["id"])
        if done is None:
            raise ApiError(409, ROUND_RACE)
        return done

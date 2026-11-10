"""Voice seed validation and publish payload: committed seed files and the JS parity golden."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.seed import VoiceSeedError, seed_publish_payload, validate_voice_seed
from app.resources import VOICE_SEED_DIR

GOLDEN = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "parity"
    / "backoffice-backend"
    / "voice-seed.json"
)

# Same values as the product repository's seed v4 (both ledgers point at the same voices).
FILES = {
    "1ai.json": {
        "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
        "voice_version_id": "b6eb6bcf-ad02-4610-a88f-4842c4abd3e8",
    },
    "3ai.json": {
        "voice_id": "8c714355-5555-471e-a565-b09c7c2edb50",
        "voice_version_id": "7711ea50-e047-42e2-b2ca-3673f447a490",
    },
    "4ai.json": {
        "voice_id": "0a34fd72-1c8d-490f-99fc-fb863f167273",
        "voice_version_id": "548189c9-ffcb-4064-89a9-48ab61bd498c",
        "baseline_is_neutral": False,
    },
    "1en.json": {
        "voice_id": "2543a035-0d46-4643-ade5-630f83f0950f",
        "voice_version_id": "eac404c7-66e5-4387-b5ba-665a39ec46d4",
        "baseline_is_neutral": False,
        "language": "en",
    },
    "1ja.json": {
        "voice_id": "c821282b-f8b6-4bd5-a5fe-25690397494e",
        "voice_version_id": "dc0bd815-814e-4ef7-bc25-3f53e43baddb",
        "baseline_is_neutral": False,
        "language": "ja",
    },
    # base 하나(2026-10-21): 생성 잡 없이 baseline 이 곧 neutral 하나 — 감정은 drama-3 지시문.
    "kof1.json": {
        "voice_id": "072c5537-e0de-4ca7-b808-1e8110ef98ed",
        "voice_version_id": "966297c3-2731-4424-aad2-309b3c9743da",
        "emotions": 1,
    },
    "kof2.json": {
        "voice_id": "fe81ff18-34a4-4628-8c41-f5bbd8650c94",
        "voice_version_id": "e2ca40e2-ef4f-455d-b80e-b7127047f106",
        "emotions": 1,
    },
    "kof3.json": {
        "voice_id": "8270c0b3-c1d9-4e09-9558-25761a2d68c8",
        "voice_version_id": "caa05e73-6250-4181-affa-f471516d47dc",
        "emotions": 1,
    },
    "kof4.json": {
        "voice_id": "0b2ffbe4-4eb5-45a4-8c91-6468df1e886d",
        "voice_version_id": "c56241f6-a8da-423b-98c9-52fb60006624",
        "emotions": 1,
    },
    "kof5.json": {
        "voice_id": "f313d247-851d-4ad0-b474-55096cd58f34",
        "voice_version_id": "d11dafb8-07ef-4a16-a566-c7eddddd1de1",
        "emotions": 1,
    },
    "kof6.json": {
        "voice_id": "c8b24c15-a249-4264-b8d8-fd225c6bf383",
        "voice_version_id": "649ccf6a-2ed5-455e-97e9-29bf24ec8595",
        "emotions": 1,
    },
    "kof7.json": {
        "voice_id": "277b81bc-59cd-42f9-a363-554be04a4035",
        "voice_version_id": "fa160be3-dcd5-411e-bb85-e16afeed1363",
        "emotions": 1,
    },
    "kof8.json": {
        "voice_id": "1781c23f-22be-43bd-9738-d0161a7e845d",
        "voice_version_id": "3cc9bea5-0a3a-4897-93b1-e41c86684aea",
        "emotions": 1,
    },
    "kof9.json": {
        "voice_id": "9e0e0540-5619-46a9-b24f-10b3d4a682c9",
        "voice_version_id": "d32e1139-33af-4005-b114-9b448de9509b",
        "emotions": 1,
    },
    "kof10.json": {
        "voice_id": "3c084d4f-d510-4694-8a42-6fd356a8eb23",
        "voice_version_id": "18fd4f90-a68e-4bbb-91be-a7449260bab9",
        "emotions": 1,
    },
    "kof11.json": {
        "voice_id": "92b2ee5c-0991-413e-90cc-7632e636e86b",
        "voice_version_id": "b5bf323d-940a-4de2-a7d5-852ec4785223",
        "emotions": 1,
    },
    "kof12.json": {
        "voice_id": "105badef-01c2-43d8-a840-65682b91c911",
        "voice_version_id": "c3d75754-0f8f-4563-a424-78abf1010d91",
        "emotions": 1,
    },
    "kof13.json": {
        "voice_id": "8f30205f-b813-4031-9008-cdbb82cf5daf",
        "voice_version_id": "c9669179-0086-4374-9d99-05d477e0f202",
        "emotions": 1,
    },
    "kof14.json": {
        "voice_id": "0fb5100a-8ad6-43a8-81c5-236e5e750846",
        "voice_version_id": "d5021b55-a0c8-4754-a0d6-722c832d1910",
        "emotions": 1,
    },
    "kom1.json": {
        "voice_id": "4c42b901-b1fb-4504-b906-236082883893",
        "voice_version_id": "674aa573-2984-4b15-a367-e0e9832ef147",
        "emotions": 1,
    },
    "kom2.json": {
        "voice_id": "123317ec-b985-4f91-af39-47e493fa9333",
        "voice_version_id": "a0e73b86-3832-4167-bd6c-5e34f6c730d0",
        "emotions": 1,
    },
    "kom3.json": {
        "voice_id": "da96928d-529e-4155-b34b-73d1eb9970d9",
        "voice_version_id": "56090ed5-fa7b-4c62-a71f-05e356860b3e",
        "emotions": 1,
    },
    "kom4.json": {
        "voice_id": "df9bedb1-ea7e-477c-bd8e-ec4f42a0f3e6",
        "voice_version_id": "9d977470-1c22-434f-9320-1ac070590725",
        "emotions": 1,
    },
    "kom5.json": {
        "voice_id": "98f18bc9-4785-42da-acb0-5e49521f9dda",
        "voice_version_id": "c0a16149-9b04-434e-8c31-8392e7b573d1",
        "emotions": 1,
    },
}


def load(name: str) -> dict[str, Any]:
    return json.loads((VOICE_SEED_DIR / name).read_text(encoding="utf-8"))


def golden_cases(function: str) -> list[dict[str, Any]]:
    if not GOLDEN.is_file():
        return []
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["functions"][function]["cases"]


def test_committed_seeds_share_uuids_with_product_seed_v4() -> None:
    seen: set[str] = set()
    for name, expected in FILES.items():
        seed = validate_voice_seed(load(name))
        assert seed["voice_id"] == expected["voice_id"]
        assert seed["publication"]["voice_version_id"] == expected["voice_version_id"]
        assert seed["publication"]["version"] == 1
        assert seed["baseline"]["version"] == 1
        assert len(seed["emotions"]) == expected.get("emotions", 6)
        neutral = next(entry for entry in seed["emotions"] if entry["emotion"] == "neutral")
        # 1-ai·3-ai 는 클론된 neutral 이 곧 baseline 이고, 4-ai 는 목소리 디자인 base(0965c95a…)
        # 위에 neutral 축이 따로 승격됐다 — baseline 과 neutral 모델의 Fish 참조가 다른 첫 seed.
        if expected.get("baseline_is_neutral", True):
            assert (
                neutral["model"]["provider_reference_id"]
                == seed["baseline"]["provider_reference_id"]
            )
        else:
            assert (
                neutral["model"]["provider_reference_id"]
                != seed["baseline"]["provider_reference_id"]
            )
        ids = [
            seed["voice_id"],
            seed["baseline"]["id"],
            seed["publication"]["id"],
            seed["publication"]["voice_version_id"],
            *[value for entry in seed["emotions"] for value in (entry["id"], entry["model"]["id"])],
        ]
        for identifier in ids:
            assert identifier not in seen
            seen.add(identifier)


def test_seed_publish_payload_shape() -> None:
    seed = load("1ai.json")
    payload = seed_publish_payload(seed)
    assert payload["name"] == "1-ai"
    # 한 Voice 는 언어 하나 — 발행 몸통이 언어를 싣는다(제품 publish 계약의 필수 필드).
    assert list(payload)[:2] == ["name", "language"] and payload["language"] == "ko"
    assert list(payload["baseline"]) == ["id", "version", "provider", "provider_reference_id"]
    assert len(payload["emotions"]) == 6
    assert list(payload["emotions"][0]["model"]) == [
        "id",
        "version",
        "provider",
        "provider_reference_id",
    ]
    assert payload["source"] == {
        "publication_id": seed["publication"]["id"],
        "draft_id": None,
        "draft_revision": None,
    }
    assert payload["published_by"] == "seed"


def test_validation_rejects_bad_uuid_empty_evidence_duplicates_and_version() -> None:
    bad = load("1ai.json")
    bad["voice_id"] = "not-a-uuid"
    with pytest.raises(VoiceSeedError, match="voice_id"):
        validate_voice_seed(bad)
    empty = load("1ai.json")
    empty["emotions"][0]["best_for"] = []
    with pytest.raises(VoiceSeedError, match="best_for"):
        validate_voice_seed(empty)
    duplicate = load("1ai.json")
    duplicate["emotions"][1]["model"]["id"] = duplicate["emotions"][0]["model"]["id"]
    with pytest.raises(VoiceSeedError, match="중복 model id"):
        validate_voice_seed(duplicate)
    v2 = load("1ai.json")
    v2["version"] = 2
    with pytest.raises(VoiceSeedError, match="version은 1"):
        validate_voice_seed(v2)


def test_language_defaults_to_ko_with_a_warning_and_rejects_malformed_tags(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # language 는 2026-09-25 에 들어왔고 형식 버전은 올리지 않았다 — 없으면 ko 로 읽되 경고,
    # 있으면 문법만 본다.
    legacy = load("1ai.json")
    del legacy["language"]
    with caplog.at_level("WARNING", logger="app.domain.voice.seed"):
        assert validate_voice_seed(legacy) is legacy
    assert legacy["language"] == "ko"
    assert any("language" in record.getMessage() for record in caplog.records)
    assert seed_publish_payload(legacy)["language"] == "ko"

    english = load("1ai.json")
    english["language"] = "en"
    caplog.clear()
    validate_voice_seed(english)
    assert not caplog.records, "값이 있으면 경고하지 않는다"
    assert seed_publish_payload(english)["language"] == "en"

    bad = load("1ai.json")
    bad["language"] = "Korean"
    with pytest.raises(VoiceSeedError, match="language"):
        validate_voice_seed(bad)


@pytest.mark.skipif(not GOLDEN.is_file(), reason="Task 0 parity golden voice-seed.json is absent")
@pytest.mark.parametrize("case", golden_cases("validateVoiceSeed"), ids=lambda case: case["name"])
def test_validate_voice_seed_matches_js_golden(case: dict[str, Any]) -> None:
    (config,) = copy.deepcopy(case["input"])
    if "error" in case:
        with pytest.raises(VoiceSeedError) as raised:
            validate_voice_seed(config)
        assert str(raised.value) == case["error"]["message"]
    else:
        assert case["output"] == {"$input_ref": 0}
        assert validate_voice_seed(config) is config


@pytest.mark.skipif(not GOLDEN.is_file(), reason="Task 0 parity golden voice-seed.json is absent")
@pytest.mark.parametrize("case", golden_cases("seedPublishPayload"), ids=lambda case: case["name"])
def test_seed_publish_payload_matches_js_golden(case: dict[str, Any]) -> None:
    (config,) = copy.deepcopy(case["input"])
    result = seed_publish_payload(config)
    # Same content and the same key order as JSON.stringify of the JS object.
    assert json.dumps(result, ensure_ascii=False) == json.dumps(case["output"], ensure_ascii=False)

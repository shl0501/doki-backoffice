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
        assert len(seed["emotions"]) == 7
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
    assert len(payload["emotions"]) == 7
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

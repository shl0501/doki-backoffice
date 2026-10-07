"""Intentional change #4 (explicit None for base.reference_id) and the single reference-id check."""

import copy
from typing import Any

import pytest

from app.domain.voice import (
    pipeline_config,
    reference_id,
    runner_decisions,
    stage_helpers,
    voice_profiles,
)
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.pipeline_config import (
    calibration_language,
    resolved_calibration,
    validate_pipeline_config,
)
from tests.parity.golden import decode, load

CALIBRATION_MAP = {"ko": "ja", "ja": "ja", "en": "en"}


def _committed_1ai() -> dict[str, Any]:
    cases = load("voice-lab-lib/pipeline-config.json")["functions"]["validatePipelineConfig"][
        "cases"
    ]
    config = decode(
        next(case for case in cases if case["name"] == "committed 1ai passes")["input"][0]
    )
    # The golden predates the per-language map (2026-09-26, intentional change #7).
    config["calibration"].pop("language")
    config["calibration"]["language_by_voice_language"] = dict(CALIBRATION_MAP)
    return config


# -- intentional change #7: calibration language per Voice language ---------------------------


@pytest.mark.parametrize(
    "section, field, value",
    [
        ("base", "script_file_by_voice_language", ["hi"]),
        ("base", "script_file_by_voice_language", {"HI": "assets/hi.txt"}),
        ("base", "script_file_by_voice_language", {"hi": ""}),
        ("voice_design", "language_by_voice_language", None),
        ("voice_design", "language_by_voice_language", {"hi": "Hindi"}),
        ("emotion_loop", "evidence_language_by_voice_language", {"hi": "Hindi"}),
    ],
)
def test_language_specific_base_and_design_mappings_reject_invalid_config(section, field, value):
    config = _committed_1ai()
    config[section][field] = value
    with pytest.raises(VoiceDomainError, match=field):
        validate_pipeline_config(config)


def test_calibration_language_map_is_required() -> None:
    config = _committed_1ai()
    del config["calibration"]["language_by_voice_language"]
    with pytest.raises(VoiceDomainError, match="language_by_voice_language 가 필요합니다"):
        validate_pipeline_config(config)


def test_the_legacy_calibration_language_key_is_refused() -> None:
    config = _committed_1ai()
    config["calibration"]["language"] = "ja"
    with pytest.raises(VoiceDomainError, match="calibration.language 는 없어졌습니다"):
        validate_pipeline_config(config)


@pytest.mark.parametrize("bad", [{"ko": ""}, {"ko": "Japanese"}, {"KO": "ja"}, {"ko": 3}])
def test_calibration_language_map_values_are_language_tags(bad: dict[str, Any]) -> None:
    config = _committed_1ai()
    config["calibration"]["language_by_voice_language"] = bad
    with pytest.raises(VoiceDomainError, match="언어 태그여야 합니다"):
        validate_pipeline_config(config)


def test_calibration_language_resolves_per_voice_language() -> None:
    config = validate_pipeline_config(_committed_1ai())
    # ko and ja Voices calibrate on Japanese popular voices, en on English ones.
    assert [calibration_language(config, tag) for tag in ("ko", "ja", "en")] == ["ja", "ja", "en"]
    assert resolved_calibration(config, "en")["language"] == "en"
    assert resolved_calibration(config, "en")["sort_by"] == config["calibration"]["sort_by"]
    with pytest.raises(VoiceDomainError, match="보정 언어 매핑에 Voice 언어 fr 가 없습니다"):
        calibration_language(config, "fr")


def test_base_reference_id_null_means_no_existing_base() -> None:
    config = _committed_1ai()
    config["base"]["reference_id"] = None
    assert validate_pipeline_config(config) is config


def test_base_reference_id_absent_is_accepted() -> None:
    config = _committed_1ai()
    config["base"].pop("reference_id", None)
    assert validate_pipeline_config(config) is config


@pytest.mark.parametrize("bad", ["", "한글", "a" * 129, "abc\n", "a b"])
def test_base_reference_id_bad_strings_are_rejected(bad: str) -> None:
    config = copy.deepcopy(_committed_1ai())
    config["base"]["reference_id"] = bad
    with pytest.raises(VoiceDomainError, match="config.base.reference_id 형식이 잘못되었습니다."):
        validate_pipeline_config(config)


def test_reference_id_pattern_has_one_source() -> None:
    assert pipeline_config.REFERENCE_ID_PATTERN is reference_id.REFERENCE_ID_PATTERN
    for module in (pipeline_config, runner_decisions, stage_helpers, voice_profiles):
        assert module.is_reference_id is reference_id.is_reference_id
    assert reference_id.is_reference_id("abc_DEF-123")
    assert not reference_id.is_reference_id(None)
    assert not reference_id.is_reference_id("abc\n")  # JS `$` does not match before a newline

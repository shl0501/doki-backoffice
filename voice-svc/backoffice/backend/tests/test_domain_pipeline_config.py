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
from app.domain.voice.pipeline_config import validate_pipeline_config
from tests.parity.golden import decode, load


def _committed_1ai() -> dict[str, Any]:
    cases = load("voice-lab-lib/pipeline-config.json")["functions"]["validatePipelineConfig"][
        "cases"
    ]
    return decode(
        next(case for case in cases if case["name"] == "committed 1ai passes")["input"][0]
    )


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

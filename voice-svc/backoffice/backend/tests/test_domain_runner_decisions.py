"""Intentional change #2: a new run without a run id is rejected instead of --run-id=undefined."""

from typing import Any

import pytest

from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.runner_decisions import (
    build_pipeline_args,
    map_result_to_status,
    validate_language_flag,
)


@pytest.mark.parametrize(
    "job",
    [None, {}, {"flags": None}, {"run_id": None}, {"run_id": ""}, {"flags": {"resume": ""}}],
)
def test_new_run_without_run_id_raises(job: Any) -> None:
    with pytest.raises(VoiceDomainError, match="run_id"):
        build_pipeline_args(job, "/cfg/x.json")


def test_resume_does_not_need_a_run_id() -> None:
    assert build_pipeline_args({"flags": {"resume": "r1"}}, "/cfg/x.json") == ["--resume=r1"]


def test_new_run_with_run_id_keeps_js_argv() -> None:
    job = {"run_id": "20260819-101010", "flags": {"base_reference_id": "abc", "auto_select": True}}
    assert build_pipeline_args(job, "/c.json", decisions_path="/d.json") == [
        "--config=/c.json",
        "--run-id=20260819-101010",
        "--base-reference-id=abc",
        "--auto-select",
        "--clip-decisions=/d.json",
    ]


def test_language_rides_on_new_runs_only() -> None:
    job = {"run_id": "r", "flags": {"language": "en"}}
    assert build_pipeline_args(job, "/c.json") == [
        "--config=/c.json",
        "--run-id=r",
        "--language=en",
    ]
    resumed = {"flags": {"resume": "r1", "language": "en"}}
    assert build_pipeline_args(resumed, "/c.json") == ["--resume=r1"]


def test_language_flag_is_a_language_tag_or_absent() -> None:
    assert validate_language_flag({}) is None
    assert validate_language_flag({"language": "ja"}) == "ja"
    with pytest.raises(VoiceDomainError, match="language"):
        validate_language_flag({"language": "Korean"})


def test_exit_code_must_be_numeric_zero() -> None:
    assert map_result_to_status({"status": "done"}, 0) == "done"
    assert map_result_to_status({"status": "done"}, False) == "failed"
    assert map_result_to_status({"status": "done"}, "0") == "failed"

from __future__ import annotations

from types import SimpleNamespace

import pytest

from relationship_quest_eval.judge_evaluators import (
    JudgeEvaluatorError,
    load_judge_evaluators,
    verify_judge_evaluators,
)
from relationship_quest_eval.score_catalog import (
    JUDGE_ELIGIBLE_TRIAGE_CONFIGS,
    JUDGE_SCORE_NAMES,
    JUDGE_TO_HUMAN_SCORE,
)


class FakeEvaluators:
    def __init__(self, remote: list[SimpleNamespace]) -> None:
        self.remote = remote

    def list(self, *, page: int, limit: int):
        start = (page - 1) * limit
        return SimpleNamespace(data=self.remote[start : start + limit])


class FakeClient:
    def __init__(self, remote: list[SimpleNamespace]) -> None:
        self.api = SimpleNamespace(unstable=SimpleNamespace(evaluators=FakeEvaluators(remote)))


def _remote_row(definition) -> SimpleNamespace:
    # `model_config_` is the SDK's alias for the API's modelConfig; plain `model_config`
    # collides with pydantic's own attribute and never carries the API value.
    return SimpleNamespace(
        name=definition.name,
        version=1,
        prompt=definition.prompt,
        output_definition=dict(definition.output_definition),
        model_config_=dict(definition.model_config),
    )


def test_definitions_load_from_the_repository() -> None:
    definitions = load_judge_evaluators()

    assert [d.name for d in definitions] == [
        "persona-consistency-judge-v2",
        "response-grounding-judge-v2",
    ]
    assert [d.score_name for d in definitions] == [
        "judge_persona_consistency_v2",
        "judge_response_grounding_v2",
    ]
    for definition in definitions:
        # The reasoning contract is load-bearing: judge_report parses these labels, so a
        # definition that never names them would silently produce unparseable verdicts.
        assert "LABEL: SPEC_CITED" in definition.prompt
        assert "LABEL: INFERRED" in definition.prompt
        assert "{{input}}" in definition.prompt and "{{output}}" in definition.prompt
        assert definition.output_definition["dataType"] == "NUMERIC"
        assert definition.model_config["model"]


def test_the_evaluator_scores_are_versioned_and_map_to_human_dimensions() -> None:
    assert tuple(d.score_name for d in load_judge_evaluators()) == JUDGE_SCORE_NAMES
    assert tuple(human for _, human in JUDGE_TO_HUMAN_SCORE) == JUDGE_ELIGIBLE_TRIAGE_CONFIGS


def test_verify_reports_match_when_remote_prompt_is_identical() -> None:
    definitions = load_judge_evaluators()
    client = FakeClient([_remote_row(d) for d in definitions])

    results = verify_judge_evaluators(client, definitions=definitions)

    assert [r.status for r in results] == ["MATCH", "MATCH"]


def test_verify_reports_drift_on_a_single_character_change() -> None:
    definitions = load_judge_evaluators()
    remote = [_remote_row(d) for d in definitions]
    remote[0].prompt = remote[0].prompt.replace("3 = 스펙과", "3 = 스펙에")

    results = verify_judge_evaluators(FakeClient(remote), definitions=definitions)

    assert results[0].status == "DRIFTED"
    assert "prompt" in results[0].differences
    assert results[1].status == "MATCH"


def test_verify_reports_drift_when_the_remote_output_definition_widens_the_scale() -> None:
    # The 1-3 contract lives in outputDefinition, and judge_report's regression rule is
    # `value <= 1.0`. If someone widens the remote score description to 1-5 the judge starts
    # returning 4s, every run keeps reporting OK, and nothing else in the system looks at
    # this field — the remote evaluator is hand-edited in the UI, so this check is the only
    # thing that can notice.
    definitions = load_judge_evaluators()
    remote = [_remote_row(d) for d in definitions]
    widened = dict(remote[0].output_definition)
    widened["score"] = {"description": "1, 2, 3, 4, 5 중 하나만 반환한다."}
    remote[0].output_definition = widened

    results = verify_judge_evaluators(FakeClient(remote), definitions=definitions)

    assert results[0].status == "DRIFTED"
    assert "outputDefinition" in results[0].differences
    assert results[1].status == "MATCH"


def test_verify_reports_missing_when_the_evaluator_was_never_created() -> None:
    definitions = load_judge_evaluators()

    results = verify_judge_evaluators(FakeClient([]), definitions=definitions)

    assert [r.status for r in results] == ["MISSING", "MISSING"]


def test_loader_rejects_a_definition_without_a_model() -> None:
    with pytest.raises(JudgeEvaluatorError) as error:
        load_judge_evaluators(root=_root_with_modelless_definition())

    assert "modelConfig" in str(error.value)


def _root_with_modelless_definition():
    import json
    import tempfile
    from pathlib import Path

    from relationship_quest_eval.judge_evaluators import EVALUATOR_FILENAMES

    root = Path(tempfile.mkdtemp()) / "data" / "evaluators"
    root.mkdir(parents=True)
    source = (
        Path(__file__).parents[1]
        / "src"
        / "relationship_quest_eval"
        / "resources"
        / "evaluators"
    )
    for filename in EVALUATOR_FILENAMES:
        payload = json.loads((source / filename).read_text(encoding="utf-8"))
        payload.pop("modelConfig", None)
        (root / filename).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return root


def test_verify_matches_across_key_conventions() -> None:
    # The repository files carry the API's wire names (`dataType`); the SDK returns the
    # same payload under Python names (`data_type`). Reporting that as drift would make
    # the command cry wolf on every run, which is how a real drift eventually gets ignored.
    definitions = load_judge_evaluators()
    remote = []
    for d in definitions:
        row = _remote_row(d)
        row.output_definition = {
            "data_type": d.output_definition["dataType"],
            "reasoning": dict(d.output_definition["reasoning"]),
            "score": dict(d.output_definition["score"]),
        }
        remote.append(row)

    results = verify_judge_evaluators(FakeClient(remote), definitions=definitions)

    assert [r.status for r in results] == ["MATCH", "MATCH"]


def test_verify_still_catches_a_widened_score_range() -> None:
    # The guard the previous test must not weaken: a remote scale edit stays visible.
    definitions = load_judge_evaluators()
    remote = []
    for d in definitions:
        row = _remote_row(d)
        row.output_definition = {
            "data_type": d.output_definition["dataType"],
            "reasoning": dict(d.output_definition["reasoning"]),
            "score": {"description": "1에서 5 사이의 값을 반환한다."},
        }
        remote.append(row)

    results = verify_judge_evaluators(FakeClient(remote), definitions=definitions)

    assert [r.status for r in results] == ["DRIFTED", "DRIFTED"]
    assert "outputDefinition" in results[0].differences

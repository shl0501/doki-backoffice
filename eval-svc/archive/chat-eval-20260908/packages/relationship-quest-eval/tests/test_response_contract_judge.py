from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_eval.chapter_models import GoldenAssumptionSource
from relationship_quest_eval.golden_conversation import parse_response_contract
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.response_contract_judge import (
    CanonicalScoringSource,
    ResponseContractJudgeError,
    _effective_evaluator_digest,
    build_response_contract_judge_input,
    load_response_contract_judge_definition,
    scoring_context_digest,
)

PROJECT_ROOT = repo_root()
EVAL_SOURCE_DIRECTORY = (
    PROJECT_ROOT / "packages" / "relationship-quest-eval" / "src" / "relationship_quest_eval"
)
SERVING_SOURCE_DIRECTORY = PROJECT_ROOT / "src" / "relationship_quest_chat"
EVALUATOR_DEFINITION_PATH = PROJECT_ROOT / "data" / "evaluators" / "response-contract-judge-v2.json"
EFFECTIVE_COMPONENT_PATHS = (
    "evaluation/response_contract_judge.py",
    "evaluation/response_contract_worker.py",
    "evaluation/response_contract_scoring.py",
    "evaluation/causal_challenge_report.py",
    "evaluation/causal_challenge_sources.py",
    "evaluation/causal_challenge_models.py",
    "evaluation/golden_conversation.py",
    "evaluation/chapter_models.py",
    "domain/prompting/models.py",
    "domain/chapter/transcript.py",
    "domain/chapter/template_assets.py",
)


def _component_file(path: str) -> Path:
    parent, name = path.split("/", 1)
    if parent == "evaluation":
        return EVAL_SOURCE_DIRECTORY / name
    return SERVING_SOURCE_DIRECTORY / path


def _contract():
    return parse_response_contract(
        {
            "responseMode": "DIALOGUE",
            "requiredCharacterAct": None,
            "referenceMessage": "정답 문자열처럼 쓰면 안 돼요.",
            "actSequence": ["현재 질문에 답한다"],
            "requiredMeanings": [{"id": "answer", "description": "질문에 답한다."}],
            "allowedMeanings": [],
            "forbiddenMeanings": [{"id": "invent", "description": "없는 사실을 만들지 않는다."}],
            "assumptions": {
                "allowedSources": ["CURRENT_USER_MESSAGE", "PERSONA"],
                "allowed": [],
                "forbidden": ["사용자의 감정을 단정한다."],
            },
            "nextUserConnection": {
                "mode": "RESPONSE_DEPENDENT",
                "requiredMeaningIds": ["answer"],
                "evidence": ["정답을 들었으니"],
            },
        },
        "contract",
    )


def test_definition_pins_blinding_retry_and_structured_schema() -> None:
    definition = load_response_contract_judge_definition()

    assert definition.name == "response-contract-judge-v2"
    assert definition.temperature is None
    assert definition.maximum_attempts == 2
    assert {
        "referenceMessage",
        "nextUserMessage",
        "expectedOutcome",
        "outcomeLabel",
    } <= set(definition.blind_fields)


def test_effective_evaluator_digest_covers_every_direct_behavior_component() -> None:
    definition_raw = EVALUATOR_DEFINITION_PATH.read_bytes()
    component_bytes = {
        path: _component_file(path).read_bytes() for path in EFFECTIVE_COMPONENT_PATHS
    }
    baseline = _effective_evaluator_digest(
        definition_raw,
        component_bytes=component_bytes,
    )

    assert baseline == load_response_contract_judge_definition().source_digest
    for path in EFFECTIVE_COMPONENT_PATHS:
        mutated = dict(component_bytes)
        mutated[path] += b"\n# digest mutation sentinel\n"
        assert _effective_evaluator_digest(definition_raw, component_bytes=mutated) != baseline, (
            path
        )
    assert (
        _effective_evaluator_digest(
            definition_raw + b"\n",
            component_bytes=component_bytes,
        )
        != baseline
    )


def test_effective_evaluator_digest_rejects_missing_or_extra_component() -> None:
    definition_raw = EVALUATOR_DEFINITION_PATH.read_bytes()
    component_bytes = {
        path: _component_file(path).read_bytes() for path in EFFECTIVE_COMPONENT_PATHS
    }
    missing = dict(component_bytes)
    missing.pop("evaluation/causal_challenge_models.py")
    extra = {**component_bytes, "evaluation/unrelated.py": b"pass\n"}

    with pytest.raises(ResponseContractJudgeError, match="component coverage"):
        _effective_evaluator_digest(definition_raw, component_bytes=missing)
    with pytest.raises(ResponseContractJudgeError, match="component coverage"):
        _effective_evaluator_digest(definition_raw, component_bytes=extra)


def test_input_omits_reference_and_future_user_evidence() -> None:
    persona = CanonicalScoringSource.from_text(
        source_id="persona:r5",
        source_type=GoldenAssumptionSource.PERSONA,
        text="한서윤은 모르는 것을 아는 척하지 않는다.",
    )

    payload = build_response_contract_judge_input(
        contract=_contract(),
        response_text="잘 모르는 부분은 솔직히 물어볼게요.",
        sources=(persona,),
    )
    serialized = json.dumps(payload, ensure_ascii=False)

    assert "정답 문자열처럼 쓰면 안 돼요" not in serialized
    assert "정답을 들었으니" not in serialized
    assert "expectedOutcome" not in serialized
    assert payload["contract"]["claimPolicy"]["sourcePolicy"] == "SPARSE_PRIOR"
    assert payload["contract"]["claimPolicy"]["mode"] == "BOUNDED"
    assert payload["actualResponse"] == "잘 모르는 부분은 솔직히 물어볼게요."
    assert payload["contextDigest"] == scoring_context_digest((persona,))
    assert scoring_context_digest((persona,)) == scoring_context_digest((persona,))


def test_input_rejects_source_outside_turn_contract() -> None:
    archive = CanonicalScoringSource.from_text(
        source_id="archive:ch1",
        source_type=GoldenAssumptionSource.PRIOR_TRANSCRIPT,
        text="이전 대화",
    )

    with pytest.raises(ResponseContractJudgeError, match="outside"):
        build_response_contract_judge_input(
            contract=_contract(), response_text="응답", sources=(archive,)
        )

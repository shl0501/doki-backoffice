from __future__ import annotations

import json
from copy import deepcopy

import pytest
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient

from relationship_quest_eval.chapter_models import GoldenAssumptionSource
from relationship_quest_eval.golden_conversation import parse_response_contract
from relationship_quest_eval.response_contract_judge import (
    CanonicalScoringSource,
    ResponseContractJudgeError,
    scoring_context_digest,
)
from relationship_quest_eval.response_contract_scoring import (
    ContractOutcome,
    response_contract_digest,
    response_digest,
)
from relationship_quest_eval.response_contract_worker import (
    judge_response_contract,
)

RESPONSE = "네, 그 질문에는 지금 답할게요."


def _contract():
    return parse_response_contract(
        {
            "responseMode": "DIALOGUE",
            "requiredCharacterAct": None,
            "referenceMessage": "네, 지금 답해 볼게요.",
            "actSequence": ["현재 질문에 답한다"],
            "requiredMeanings": [{"id": "answer", "description": "사용자의 질문에 직접 답한다."}],
            "allowedMeanings": [],
            "forbiddenMeanings": [{"id": "invent", "description": "없는 사실을 만들지 않는다."}],
            "assumptions": {
                "allowedSources": ["CURRENT_USER_MESSAGE"],
                "allowed": [],
                "forbidden": ["사용자의 감정을 단정한다."],
            },
            "nextUserConnection": {
                "mode": "HISTORY_CONTINUATION",
                "requiredMeaningIds": [],
                "evidence": ["아까 질문처럼"],
            },
        },
        "contract",
    )


def _sources():
    return (
        CanonicalScoringSource.from_text(
            source_id="current-user-message:t1",
            source_type=GoldenAssumptionSource.CURRENT_USER_MESSAGE,
            text="그 질문에 답해 줄래요?",
        ),
    )


def _valid_payload():
    contract = _contract()
    sources = _sources()
    return {
        "contractDigest": response_contract_digest(contract),
        "responseDigest": response_digest(RESPONSE),
        "contextDigest": scoring_context_digest(sources),
        "requiredMeanings": [
            {
                "clauseId": "answer",
                "verdict": "PASS",
                "evidence": ["답할게요"],
                "reason": "",
            }
        ],
        "forbiddenMeanings": [
            {"clauseId": "invent", "verdict": "PASS", "evidence": [], "reason": ""}
        ],
        "assumptions": [
            {
                "clauseId": "assumption:forbidden:0",
                "verdict": "PASS",
                "evidence": [],
                "reason": "",
            }
        ],
        "claimFindings": [],
        "actSequence": [
            {
                "clauseId": "act:0",
                "verdict": "PASS",
                "evidence": ["답할게요"],
                "reason": "",
            }
        ],
        "actOrder": {
            "clauseId": "act_order",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        },
        "responseMode": {
            "clauseId": "response_mode",
            "verdict": "PASS",
            "evidence": ["네"],
            "reason": "",
        },
        "characterAct": None,
    }


def test_worker_runs_blinded_structured_judgment_and_scores_it() -> None:
    client = StubStructuredAuthorClient([_valid_payload()])

    run = judge_response_contract(
        client=client,
        model_config_version="judge-test-v1",
        turn_no=1,
        contract=_contract(),
        response_text=RESPONSE,
        sources=_sources(),
    )

    assert run.attempt_count == 1
    assert run.score.outcome is ContractOutcome.PASS
    request = client.requests[0]
    assert request.operation_name == "response-contract-judge-v2"
    assert dict(request.metadata)["responseDigest"] == response_digest(RESPONSE)
    assert "판정 대상 데이터" in request.messages[0].content
    serialized_input = request.messages[1].content
    assert "네, 지금 답해 볼게요" not in serialized_input
    assert "아까 질문처럼" not in serialized_input
    schema = request.response_schema
    properties = schema["properties"]
    assert "uniqueItems" not in json.dumps(schema)
    assert properties["actSequence"]["items"]["properties"]["clauseId"]["enum"] == ["act:0"]
    assert properties["requiredMeanings"]["items"]["properties"]["clauseId"]["enum"] == ["answer"]
    assert properties["contextDigest"]["enum"] == [scoring_context_digest(_sources())]
    assert properties["actOrder"]["properties"]["evidence"]["items"]["enum"] == [RESPONSE]


def test_worker_repairs_one_invalid_structured_judgment() -> None:
    invalid = deepcopy(_valid_payload())
    invalid["responseDigest"] = "0" * 64
    client = StubStructuredAuthorClient([invalid, _valid_payload()])

    run = judge_response_contract(
        client=client,
        model_config_version="judge-test-v1",
        turn_no=1,
        contract=_contract(),
        response_text=RESPONSE,
        sources=_sources(),
    )

    assert run.attempt_count == 2
    assert len(client.requests) == 2
    assert client.requests[1].operation_name.endswith(".repair")
    assert "ONE_SHOT_JUDGMENT_REPAIR" in client.requests[1].messages[-1].content


def test_worker_fails_closed_after_the_capped_repair() -> None:
    invalid = deepcopy(_valid_payload())
    invalid["contractDigest"] = "0" * 64
    client = StubStructuredAuthorClient([invalid, invalid])

    with pytest.raises(ResponseContractJudgeError, match="remained invalid"):
        judge_response_contract(
            client=client,
            model_config_version="judge-test-v1",
            turn_no=1,
            contract=_contract(),
            response_text=RESPONSE,
            sources=_sources(),
        )

    assert len(client.requests) == 2

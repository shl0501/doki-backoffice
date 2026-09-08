from __future__ import annotations

import pytest
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.legacy.author_turn import (
    AuthorOutputInvalidAfterRepair,
    AuthorTurnGenerator,
)
from relationship_quest_eval.legacy.prompt_models import PromptBuildInput
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def valid_payload() -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "작품마다 다르긴 해요. 혹시 어떤 걸 보셨어요?",
        "assessment": {
            "impacts": [
                {
                    "axis": "FAMILIARITY",
                    "direction": "UP",
                    "magnitude": "SMALL",
                    "reasonCode": "RESPECTFUL_CURIOSITY",
                    "evidence": "사용자의 뮤지컬 경험을 구체적으로 물었다.",
                }
            ],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": True,
        },
    }


def invalid_payload() -> dict[str, object]:
    payload = valid_payload()
    payload["dialogue"] = "현재 호감도 점수를 알려줄게."
    return payload


def prompt_input() -> PromptBuildInput:
    return PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(),
        current_user_message="뮤지컬은 좀 지루하지 않아?",
        turn_no=1,
    )


def test_valid_first_response_uses_one_provider_call() -> None:
    client = StubStructuredAuthorClient([valid_payload()])
    generator = AuthorTurnGenerator.from_project_root(
        client=client,
        project_root=PROJECT_ROOT,
    )

    result = generator.generate(prompt_input=prompt_input())

    assert len(client.requests) == 1
    assert result.attempt_count == 1
    assert result.repaired is False
    assert len(result.completions) == 1
    assert result.attempt_validation_codes == ((),)
    assert result.provider == "stub"
    assert result.compiled_prompt.bundle_version == "core-dating-product-combined-v2"
    assert result.compiled_prompt.service_contract_version == "core-service-contract-v6"
    assert result.compiled_prompt.rule_set_version == "core-relationship-rules-v1"


def test_invalid_first_response_is_repaired_exactly_once() -> None:
    client = StubStructuredAuthorClient([invalid_payload(), valid_payload()])
    generator = AuthorTurnGenerator.from_project_root(
        client=client,
        project_root=PROJECT_ROOT,
    )

    result = generator.generate(prompt_input=prompt_input())

    assert len(client.requests) == 2
    assert result.attempt_count == 2
    assert result.repaired is True
    assert len(result.completions) == 2
    assert result.attempt_validation_codes[0] == ("INTERNAL_RULE_LEAKAGE",)
    assert len(result.attempt_prompt_hashes) == 2
    assert result.attempt_prompt_hashes[0] != result.attempt_prompt_hashes[1]
    assert client.requests[0].model_config_version == client.requests[1].model_config_version
    assert "INTERNAL_RULE_LEAKAGE" in client.requests[1].messages[-1].content
    assert "$.dialogue" in client.requests[1].messages[-1].content
    assert "같은 잘못된 조합을 반복하지 말고" in client.requests[1].messages[-1].content


def test_second_invalid_response_fails_without_a_third_call() -> None:
    client = StubStructuredAuthorClient([invalid_payload(), invalid_payload()])
    generator = AuthorTurnGenerator.from_project_root(
        client=client,
        project_root=PROJECT_ROOT,
    )

    with pytest.raises(AuthorOutputInvalidAfterRepair) as captured:
        generator.generate(prompt_input=prompt_input())

    assert captured.value.code == "AUTHOR_OUTPUT_INVALID_AFTER_REPAIR"
    assert len(client.requests) == 2

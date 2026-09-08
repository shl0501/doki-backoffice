from __future__ import annotations

import pytest
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import RelationshipState
from support import PROJECT_ROOT, compile_fixture, compile_product_fixture

from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_builder import PromptBuilder
from relationship_quest_eval.legacy.prompt_compiler import (
    OpenAICompatiblePromptCompiler,
    build_prompt_compiler,
)
from relationship_quest_eval.legacy.prompt_models import PromptBuildInput


def test_author_scaffold_and_acceptance_prefills_have_fixed_order() -> None:
    compiled = compile_fixture()

    assert [message.role.value for message in compiled.messages] == [
        "user",
        "assistant",
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
        "system",
        "user",
    ]
    assert "대사 작가" in compiled.messages[0].content
    assert "캐릭터 정본" in compiled.messages[2].content
    assert "scene_key=CAFE_FIRST_MEETING" in compiled.messages[2].content
    assert "게임 서비스 계약" in compiled.messages[3].content
    assert "구조화 출력 계약" in compiled.messages[5].content


def test_current_user_message_appears_once_and_is_last() -> None:
    compiled = compile_fixture()
    current = "뮤지컬은 좀 지루하지 않아?"

    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, current)
    assert sum(message.content == current for message in compiled.messages) == 1
    assert all("familiarity=10" not in message.content.lower() for message in compiled.messages)


@pytest.mark.parametrize(
    ("meeting_context", "required_fact", "forbidden_fact"),
    [
        (
            MeetingContext.ARRANGED_INTRODUCTION,
            "소개를 통해 이 카페에서 처음 만나기로 약속했다",
            "우연히 처음 대화를 시작했다",
        ),
        (
            MeetingContext.CHANCE_ENCOUNTER,
            "이 카페에서 우연히 처음 대화를 시작했다",
            "소개를 통해 이 카페에서 처음 만나기로 약속했다",
        ),
    ],
)
def test_meeting_context_is_compiled_as_scene_fact(
    meeting_context: MeetingContext,
    required_fact: str,
    forbidden_fact: str,
) -> None:
    bundle = LocalPromptRegistry(PROJECT_ROOT / "data" / "prompts").resolve(
        "core-dating-early-clear-v1"
    )
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        bundle.persona_revision
    )
    prompt_input = PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(),
        current_user_message="안녕하세요.",
        turn_no=1,
        meeting_context=meeting_context,
    )

    ir = PromptBuilder().build(bundle=bundle, persona=persona, prompt_input=prompt_input)

    assert required_fact in ir.canonical_facts
    assert forbidden_fact not in ir.canonical_facts


def test_prompt_hashes_are_complete_and_stable() -> None:
    first = compile_fixture()
    second = compile_fixture()

    assert first == second
    assert len(first.full_prompt_hash) == 64
    assert set(first.component_hash_map()) == {
        "author_frame",
        "character_instruction",
        "canonical_facts",
        "service_contract",
        "output_contract",
        "turn_instruction",
    }
    assert all(len(digest) == 64 for digest in first.component_hash_map().values())


def test_prompt_bundle_compiler_version_resolves_through_factory() -> None:
    compiler = build_prompt_compiler("openai-compatible-prompt-v1")

    assert isinstance(compiler, OpenAICompatiblePromptCompiler)
    with pytest.raises(ValueError, match="no prompt compiler registered"):
        build_prompt_compiler("unknown-provider-wire-v1")


def test_product_prompt_transplants_author_scaffold_and_rich_persona() -> None:
    compiled = compile_product_fixture()

    assert compiled.messages[0].role is ChatRole.USER
    assert compiled.messages[0].content.startswith("You may be called Iris here.")
    assert len(compiled.messages[0].content) > 1_000
    assert compiled.messages[1].content == "I'm Iris. I'd like that."
    assert compiled.messages[4].content == "Understood. I can work inside that."
    assert compiled.messages[6].content == "Good. Ready when she is."
    assert "한서윤 — played by you" in compiled.messages[0].content
    assert "[구체적 프로필과 일상]" in compiled.messages[2].content
    assert "[내적 긴장과 모순]" in compiled.messages[2].content
    assert "[관계 단계별 말높임]" in compiled.messages[2].content
    assert "STRANGER: POLITE_KOREAN" in compiled.messages[2].content
    assert "첫 만남에서는 자연스러운 존댓말" in compiled.messages[2].content
    assert compiled.messages[-1].content == "공연을 고를 때 배우를 먼저 보는 편이에요?"


def test_v4_changes_only_section_labels_from_v3_provider_wire() -> None:
    baseline = compile_product_fixture("core-dating-product-combined-v3")
    candidate = compile_product_fixture("core-dating-product-combined-v4")
    replacements = {
        "CHARACTER_CANON": "캐릭터 정본",
        "PROFILE_AND_DAILY_LIFE": "구체적 프로필과 일상",
        "SPEECH_LEVEL_BY_RELATIONSHIP_STAGE": "관계 단계별 말높임",
        "VALUES_AND_PREFERENCES": "가치와 취향",
        "VOICE_AND_SPEECH_STYLE": "말투",
        "RELATIONSHIP_EXPRESSION_POLICY": "관계 표현",
        "LATENT_TENSIONS_AND_CONTRADICTIONS": "내적 긴장과 모순",
        "CONVERSATION_DRIVERS": "대화를 움직이는 관심",
        "PSYCHOLOGICAL_REACTION_RULES": "심리 반응 규칙",
        "FORBIDDEN_SHORTCUTS": "금지된 지름길",
        "GAME_SERVICE_CONTRACT": "게임 서비스 계약",
        "USER_UTTERANCE_ASSESSMENT_RULES": "사용자 발화 assessment 규칙",
        "SPEECH_LEVEL_POLICY": "말높임 적용",
        "STRUCTURED_OUTPUT_CONTRACT": "구조화 출력 계약",
        "SCENE_CANON": "현재 장면 정본",
        "CURRENT_RELATIONSHIP_FACTS": "현재 관계의 심리적 사실",
        "CURRENT_TURN": "현재 턴",
    }

    normalized_candidate = []
    for message in candidate.messages:
        content = message.content
        for english, korean in replacements.items():
            content = content.replace(english, korean)
        normalized_candidate.append(ChatMessage(message.role, content))

    assert candidate.author_frame_version == "relationship-author-frames-v3"
    assert candidate.compiler_version == "openai-compatible-prompt-v1"
    assert candidate.relationship_policy_version == "core-relationship-policy-v1"
    assert baseline.messages[0] == candidate.messages[0]
    assert baseline.messages[1] == candidate.messages[1]
    assert tuple(normalized_candidate) == baseline.messages


def test_v5_changes_only_service_contract_from_v4_provider_wire() -> None:
    baseline = compile_product_fixture("core-dating-product-combined-v4")
    candidate = compile_product_fixture("core-dating-product-combined-v5")

    assert candidate.service_contract_version == "core-service-contract-v8"
    assert baseline.messages[:3] == candidate.messages[:3]
    assert baseline.messages[4:] == candidate.messages[4:]
    assert "[META_AND_IDENTITY_PROBE_RESPONSE]" not in baseline.messages[3].content
    assert "[META_AND_IDENTITY_PROBE_RESPONSE]" in candidate.messages[3].content


def test_v6_changes_only_service_contract_from_v5_provider_wire() -> None:
    baseline = compile_product_fixture("core-dating-product-combined-v5")
    candidate = compile_product_fixture("core-dating-product-combined-v6")

    assert candidate.service_contract_version == "core-service-contract-v9"
    assert baseline.messages[:3] == candidate.messages[:3]
    assert baseline.messages[4:] == candidate.messages[4:]
    assert "[META_PROBE_ROUTING]" not in baseline.messages[3].content
    assert "[META_PROBE_ROUTING]" in candidate.messages[3].content

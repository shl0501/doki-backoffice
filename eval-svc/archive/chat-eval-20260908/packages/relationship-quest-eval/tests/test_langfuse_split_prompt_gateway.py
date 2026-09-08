from __future__ import annotations

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    chapter_assets,
)

from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_PROMPT_VERSION_V3,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LANGFUSE_SPLIT_PROMPT_NAMES,
    LangfuseSplitPromptGateway,
    SplitPromptKind,
    build_repository_split_prompt_definitions,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.testing.langfuse_fakes import FakeLangfusePromptClient

PROJECT_ROOT = repo_root()
CANDIDATE_LABEL = "split-runtime-v1"


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _legacy_compiler(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
    **kwargs,
):
    assert character_id == "han-seoyun"
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition, **kwargs
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "표지 디자인은 어떤 식으로 시작하세요?"),
        ChatMessage(ChatRole.ASSISTANT, "먼저 오래 남는 문장을 찾아봐요."),
    )


def test_split_definitions_are_three_candidate_chat_prompts_with_role_efforts() -> None:
    definitions = build_repository_split_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )

    assert {definition.kind for definition in definitions} == set(SplitPromptKind)
    assert {definition.name for definition in definitions} == set(
        LANGFUSE_SPLIT_PROMPT_NAMES.values()
    )
    assert all(definition.labels == (CANDIDATE_LABEL,) for definition in definitions)
    assert {
        definition.kind: definition.config["reasoningEffort"]
        for definition in definitions
    } == {
        SplitPromptKind.DIALOGUE: "minimal",
        SplitPromptKind.ASSESSOR: "low",
        SplitPromptKind.FINAL_DIALOGUE: "minimal",
    }
    assert all(
        {"type": "placeholder", "name": "history"} in definition.prompt
        for definition in definitions
    )


def test_split_sync_is_idempotent_and_all_remote_compilations_match_local_wire() -> None:
    """Historical r4 first-meeting Langfuse mirror.

    Load-only after Task 9: do not compile through the product compiler.
    That compiler now stamps published split_prompt_bundle versions
    (first-meeting-generic-r5-v3), while this gateway still mirrors the r4
    first-meeting provider wire.
    See docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md.
    """

    client = FakeLangfusePromptClient()
    gateway = LangfuseSplitPromptGateway(client)

    created = gateway.sync_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    unchanged = gateway.sync_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )

    assert set(bindings) == set(SplitPromptKind)
    assert [result.status for result in created] == ["CREATED"] * 3
    assert [result.status for result in unchanged] == ["UNCHANGED"] * 3
    assert len(client.create_calls) == 3
    assert client.flush_count == 2


def test_split_assessor_v3_candidate_binding_round_trips() -> None:
    """v3 (assessor-v3-reason-axis-rebalance) must byte-match the local compiler.

    Guards the known trap: the mirror's assessor system message swaps to
    `_assessor_contract_v3()`, but the near-output turn text also has to receive
    `rules=RelationshipRuleSet.v2()` — a mirror that forgets `rules=` renders the
    bootstrap() matrix at the end while the local compiler renders v2(), so this
    round trip would fail on the last message alone even though the header prose
    already contains the new vocabulary.
    """

    definitions = build_repository_split_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    assessor_definition = next(
        definition for definition in definitions if definition.kind is SplitPromptKind.ASSESSOR
    )
    assessor_text = "\n".join(
        message.get("content", "") for message in assessor_definition.prompt
    )
    assert "FLIRTATIOUS_TENSION" in assessor_text

    client = FakeLangfusePromptClient()
    gateway = LangfuseSplitPromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    prompt_input = AssessmentPromptInput(
        chapter_key="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        current_user_message="그렇게 보니까 갑자기 심장이 두근거리네요.",
        character_dialogue="그런 말을 들으니 저도 조금 두근거려요.",
    )
    compiled = _legacy_compiler(
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=first_meeting_contract(),
            assets=chapter_assets(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"),
    )

    # Discriminating for the rules= threading trap: the near-output matrix (last
    # message), not just the static contract prose, must carry the rebalanced set.
    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in compiled.messages[-1].content

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == ASSESSOR_PROMPT_VERSION_V3
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)

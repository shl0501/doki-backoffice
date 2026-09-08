from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import (
    resolve_prompt_frame,
    resolve_split_prompt_bundle,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import LEGACY_IMPLICIT_FRAME_REVISION
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
)

from relationship_quest_eval.legacy.split_compiler import (
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.observability.langfuse_first_date_prompt import (
    LANGFUSE_FIRST_DATE_PROMPT_NAMES,
    LangfuseFirstDatePromptGateway,
    build_repository_first_date_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.testing.langfuse_fakes import FakeLangfusePromptClient

PROJECT_ROOT = repo_root()
CANDIDATE_LABEL = "split-runtime-v1"

_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")
_CONTRACT = first_date_contract(assets=_ASSETS)


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


def _legacy_compiler(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_DATE_MUSICAL",
    **kwargs,
):
    assert character_id == "han-seoyun"
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition, **kwargs
    )


def _legacy_json_dialogue_compiler():
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    source = FileContentSource(PROJECT_ROOT / "data")
    json_bundle = replace(
        content.prompt_bundle,
        frame_revision=LEGACY_IMPLICIT_FRAME_REVISION,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION,
        ),
    )
    frame = resolve_prompt_frame(
        source, LEGACY_IMPLICIT_FRAME_REVISION
    )
    return compiler_for_bundle_legacy(
        json_bundle,
        frame,
        legacy_dialogue_bundle=resolve_split_prompt_bundle(
            source, "first-date-musical-r5-v6"
        ),
        legacy_dialogue_frame=frame,
        chapter_definition=content.definition,
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "이 극장 처음 와 봐요."),
        ChatMessage(ChatRole.ASSISTANT, "저는 여기 로비 분위기를 좋아해요."),
    )


def _synced_bindings():
    client = FakeLangfusePromptClient()
    gateway = LangfuseFirstDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    return gateway.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)


def test_first_date_definitions_use_first_date_names_and_acquaintance_stage() -> None:
    definitions = build_repository_first_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )

    assert {definition.name for definition in definitions} == set(
        LANGFUSE_FIRST_DATE_PROMPT_NAMES.values()
    )
    for definition in definitions:
        wire = "\n".join(
            message.get("content", "")
            for message in definition.prompt
            if message.get("type") != "placeholder"
        )
        assert "relationship_stage=ACQUAINTANCE" in wire
        assert "meeting_context" not in wire
        assert "[ACTIVITY_CANDIDATES]" in wire


def test_first_date_dialogue_binding_round_trips_as_normal_dialogue() -> None:
    bindings = _synced_bindings()
    prompt_input = DialoguePromptInput(
        chapter_key=_CONTRACT.chapter_key,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="이제 시작하나 봐요.",
    )
    compiled = _legacy_json_dialogue_compiler().compile_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    bindings[SplitPromptKind.DIALOGUE].verify_dialogue(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )


def test_first_date_assessment_binding_round_trips() -> None:
    bindings = _synced_bindings()
    prompt_input = AssessmentPromptInput(
        chapter_key=_CONTRACT.chapter_key,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="저는 달빛 도서관이 더 끌려요.",
        character_dialogue="그럼 그걸로 볼까요? 저도 그 작품 좋아해요.",
    )
    compiled = _legacy_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    bindings[SplitPromptKind.ASSESSOR].verify_assessment(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )


def test_first_date_assessor_v2_candidate_binding_round_trips() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseFirstDatePromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v2-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v2-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    prompt_input = AssessmentPromptInput(
        chapter_key=_CONTRACT.chapter_key,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="자리는 어디쯤이에요?",
        character_dialogue="무대가 잘 보이는 중앙 쪽이에요.",
    )
    compiled = _legacy_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)


def test_first_date_assessor_v3_candidate_binding_round_trips() -> None:
    """v3 (assessor-v3-reason-axis-rebalance) must byte-match the local compiler.

    Same rules= threading trap as ch1 (see the ch1 mirror's v3 test docstring):
    `_first_date_assessor_contract(..., version=...)` is already version-aware, but
    the near-output turn text also needs `rules=RelationshipRuleSet.v2()`.
    """

    definitions = build_repository_first_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="first-date-assessor-v3-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    )
    assessor_definition = next(
        definition for definition in definitions if definition.kind is SplitPromptKind.ASSESSOR
    )
    assessor_text = "\n".join(message.get("content", "") for message in assessor_definition.prompt)
    assert "FLIRTATIOUS_TENSION" in assessor_text

    client = FakeLangfusePromptClient()
    gateway = LangfuseFirstDatePromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v3-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v3-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    )
    prompt_input = AssessmentPromptInput(
        chapter_key=_CONTRACT.chapter_key,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="그렇게 보니까 갑자기 심장이 두근거리네요.",
        character_dialogue="그런 말을 들으니 저도 조금 두근거려요.",
    )
    compiled = _legacy_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in compiled.messages[-1].content

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)


def test_first_date_final_binding_round_trips() -> None:
    bindings = _synced_bindings()
    prompt_input = FinalDialoguePromptInput(
        chapter_key=_CONTRACT.chapter_key,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        user_proposal="서윤 씨한테 마음이 가요. 우리 더 자주 봐요.",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT,
        response_context="서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들인다.",
    )
    compiled = _legacy_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_final_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    bindings[SplitPromptKind.FINAL_DIALOGUE].verify_final_dialogue(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )

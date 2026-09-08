from __future__ import annotations

from dataclasses import replace

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.application.chapter_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.chapter.contract import some_date_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)

from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.legacy.split_compiler import (
    SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.observability.langfuse_some_date_prompt import (
    LANGFUSE_SOME_DATE_PROMPT_NAMES,
    LangfuseSomeDatePromptGateway,
    build_repository_some_date_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LangfuseSplitPromptError,
    SplitPromptKind,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.testing.langfuse_fakes import FakeLangfusePromptClient

PROJECT_ROOT = repo_root()
BASELINE_LABEL = "persona-r5-evaluation-baseline"
CONTRACT = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
ASSETS = load_chapter_assets(CONTRACT.chapter_key)


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


def _legacy_compiler(
    character_id: str = "han-seoyun",
    chapter_id: str = "SOME_DATE_YAJANG",
    **kwargs,
):
    source = FileContentSource(PROJECT_ROOT / "data")
    assert character_id == "han-seoyun"
    content = donor_chapter(source, chapter_id, quest_revision="han-seoyun-quest-v6")
    return compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition, **kwargs
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "오늘 야장 분위기 좋네요."),
        ChatMessage(ChatRole.ASSISTANT, "밤공기가 선선해서 저도 좋아요."),
    )


def test_some_date_definitions_are_exact_legacy_ch3_mirror() -> None:
    definitions = build_repository_some_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=BASELINE_LABEL,
    )

    assert tuple(definition.kind for definition in definitions) == tuple(SplitPromptKind)
    assert {definition.name for definition in definitions} == set(
        LANGFUSE_SOME_DATE_PROMPT_NAMES.values()
    )
    assert tuple(definition.template_digest for definition in definitions) == (
        "0c64538fe976e9751d9873abf7422f45f81339196d08f78ce03432eca7825f28",
        "657e7f36c31b5219aa54e427b7527bbdaed2002aed814e24aa57d2094df19c4b",
        "4f7a30718e2b784d881dd0abe8754d8f06bbd5d9d8760da410d53d752c1a440c",
    )
    assert all(
        definition.config["transcriptPolicyVersion"] == "legacy-relationship-canon-v1"
        and definition.config["runtimeContractVersion"] == SPLIT_RUNTIME_CONTRACT_VERSION
        and "relationshipProfileRevision" not in definition.config
        for definition in definitions
    )


def test_some_date_fake_sync_is_idempotent_and_all_roles_match_local_wire() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    created = gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    unchanged = gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    bindings = gateway.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    compiler = _legacy_compiler("han-seoyun", "SOME_DATE_YAJANG")
    common = {
        "chapter_key": CONTRACT.chapter_key,
        "scene_key": CONTRACT.scene_key,
        "meeting_context": None,
        "history": _history(),
    }
    dialogue_input = DialoguePromptInput(
        current_user_message="마감 끝난 날에는 보통 어떻게 쉬어요?",
        **common,
    )
    assessment_input = AssessmentPromptInput(
        current_user_message="힘든 이야기를 해 줘서 고마워요.",
        character_dialogue="오늘은 이상하게 솔직하게 말하고 싶었어요.",
        **common,
    )
    final_input = FinalDialoguePromptInput(
        user_proposal="서윤 씨, 좋아해요. 저랑 사귀어 주세요.",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT,
        response_context="고백을 따뜻하고 분명하게 받아들인다.",
        **common,
    )

    bindings[SplitPromptKind.DIALOGUE].verify_dialogue(
        prompt_input=dialogue_input,
        compiled_prompt=compiler.compile_dialogue(
            persona=_persona(),
            prompt_input=dialogue_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )
    bindings[SplitPromptKind.ASSESSOR].verify_assessment(
        prompt_input=assessment_input,
        compiled_prompt=compiler.compile_assessment(
            persona=_persona(),
            prompt_input=assessment_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )
    bindings[SplitPromptKind.FINAL_DIALOGUE].verify_final_dialogue(
        prompt_input=final_input,
        compiled_prompt=compiler.compile_final_dialogue(
            persona=_persona(),
            prompt_input=final_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )

    assert [result.status for result in created] == ["CREATED"] * 3
    assert [result.status for result in unchanged] == ["UNCHANGED"] * 3
    assert len(client.create_calls) == 3


def test_some_date_assessor_v2_candidate_binding_round_trips() -> None:
    """Ch3's rebalance keeps the historical "v2" name (no v1/v2 meaningfulness split
    existed to react against, see split.py's SOME_DATE_ASSESSOR_PROMPT_VERSION_V2
    docstring) — it is the same assessor-v3-reason-axis-rebalance wire as ch1/ch2's v3.

    `build_repository_some_date_prompt_definitions` had no assessor-version parameter
    before this test; this also proves the new parameter threads all the way through
    `build_missing_local_prompt_blueprints` to `SplitPromptCompiler` without disturbing
    the baseline (r4) blueprint's unrelated arm/chapter identity.
    """

    definitions = build_repository_some_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="some-date-assessor-v2-candidate",
        assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    assessor_definition = next(
        definition for definition in definitions if definition.kind is SplitPromptKind.ASSESSOR
    )
    assessor_text = "\n".join(
        message.get("content", "") for message in assessor_definition.prompt
    )
    assert "FLIRTATIOUS_TENSION" in assessor_text

    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="some-date-assessor-v2-candidate",
        assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="some-date-assessor-v2-candidate",
        assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    prompt_input = AssessmentPromptInput(
        chapter_key=CONTRACT.chapter_key,
        scene_key=CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="그렇게 보니까 갑자기 심장이 두근거리네요.",
        character_dialogue="그런 말을 들으니 저도 조금 두근거려요.",
    )
    compiled = _legacy_compiler(
        "han-seoyun",
        "SOME_DATE_YAJANG",
        some_date_assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=CONTRACT,
        assets=ASSETS,
    )

    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in compiled.messages[-1].content

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == SOME_DATE_ASSESSOR_PROMPT_VERSION_V2
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)


def test_some_date_remote_template_or_config_drift_is_rejected() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    remote = client.by_name_and_label[
        (LANGFUSE_SOME_DATE_PROMPT_NAMES[SplitPromptKind.DIALOGUE], BASELINE_LABEL)
    ]
    remote.config = {**remote.config, "templateDigest": "0" * 64}

    with pytest.raises(LangfuseSplitPromptError, match="differs"):
        gateway.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)


def test_some_date_binding_rejects_compiled_hash_or_schema_drift() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    binding = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=BASELINE_LABEL,
    )[SplitPromptKind.DIALOGUE]
    prompt_input = DialoguePromptInput(
        chapter_key=CONTRACT.chapter_key,
        scene_key=CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="마감 끝난 날에는 보통 어떻게 쉬어요?",
    )
    compiled = _legacy_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=CONTRACT,
        assets=ASSETS,
    )

    for drifted in (
        replace(compiled, prompt_hash="0" * 64),
        replace(compiled, response_schema_version="wrong-schema-v0"),
    ):
        with pytest.raises(LangfuseSplitPromptError, match="differs"):
            binding.verify_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=drifted,
            )

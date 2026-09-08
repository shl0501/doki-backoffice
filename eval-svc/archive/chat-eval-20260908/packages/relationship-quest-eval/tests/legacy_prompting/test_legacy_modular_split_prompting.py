"""Legacy (r3/r4, flat `PersonaSpec`) guard tests moved from serving
`tests/test_modular_split_prompting.py` — these prove a flat r4 persona is rejected by
the *legacy* compile branch's own guards (`_validate_legacy_context`'s "legacy persona"
message), which now live only in `relationship_quest_eval.legacy.split_compiler`
(Task 7 of the 2026-08-19 legacy-prompting-extraction design). Serving's r5-only
`SplitPromptCompiler` rejects a flat persona earlier, with a different message
("r5-only") — see `tests/test_split_prompting.py`.
"""

from __future__ import annotations

import pytest
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole, PersonaSpec
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    chapter_assets,
    chapter_contract,
)

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_uid,
)
from relationship_quest_eval.legacy.split_compiler import (
    LegacySplitPromptCompiler,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def _legacy_compiler(character_id: str, chapter_id: str) -> LegacySplitPromptCompiler:
    assert character_id == "han-seoyun"
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )


def _r5() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _r4() -> PersonaSpec:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )
    assert isinstance(persona, PersonaSpec)
    return persona


def _profile(revision: str) -> ChapterRelationshipProfileSpec:
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(revision)


def _ch1_archive() -> ChapterDialogueArchive:
    return EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-r5",
        run_id="run-ch1",
        chapter_uid=evaluation_chapter_uid("FIRST_MEETING_CAFE"),
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자 ch1"),
            ChatMessage(ChatRole.ASSISTANT, "과거 서윤 ch1"),
        ),
    )


def _dialogue_input(
    *,
    chapter_id: str,
    scene_key: str,
    meeting_context: MeetingContext | None,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    history: tuple[ChatMessage, ...] = (),
) -> DialoguePromptInput:
    return DialoguePromptInput(
        chapter_key=chapter_id,
        scene_key=scene_key,
        meeting_context=meeting_context,
        history=history,
        current_user_message="현재 사용자 발화",
        prior_chapter_transcripts=prior,
    )


def test_r5_requires_profile_and_legacy_rejects_r5_context() -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    prompt_input = _dialogue_input(
        chapter_id=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
    )

    with pytest.raises(ValueError, match="relationship profile"):
        _legacy_compiler("han-seoyun", "FIRST_MEETING_CAFE").compile_dialogue(
            persona=_r5(),
            prompt_input=prompt_input,
            contract=contract,
            assets=chapter_assets(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key),
        )
    with pytest.raises(ValueError, match="legacy persona"):
        _legacy_compiler("han-seoyun", "FIRST_MEETING_CAFE").compile_dialogue(
            persona=_r4(),
            relationship_profile=_profile("han-seoyun-first-meeting-r1"),
            prompt_input=prompt_input,
            contract=contract,
            assets=chapter_assets(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key),
        )


def test_legacy_persona_rejects_prior_transcript_instead_of_changing_r4_wire() -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")

    with pytest.raises(ValueError, match="legacy persona"):
        _legacy_compiler("han-seoyun", "FIRST_MEETING_CAFE").compile_dialogue(
            persona=_r4(),
            prompt_input=_dialogue_input(
                chapter_id=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                prior=(_ch1_archive(),),
            ),
            contract=contract,
            assets=chapter_assets(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key),
        )

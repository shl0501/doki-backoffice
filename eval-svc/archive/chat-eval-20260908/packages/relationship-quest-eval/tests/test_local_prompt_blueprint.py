from __future__ import annotations

from relationship_quest_chat.adapters.content.file_source import FileContentSource

from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.local_prompt_blueprint import (
    ArmPromptKey,
    MessageListPlaceholder,
    build_missing_local_prompt_blueprints,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def test_candidate_blueprints_use_published_bundle_versions() -> None:
    source = FileContentSource(PROJECT_ROOT / "data")
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)
    candidates = tuple(item for item in blueprints if item.key.arm == "candidate")

    assert len(candidates) == 9
    for blueprint in candidates:
        content = donor_chapter(source, blueprint.key.chapter_id)
        expected = {
            SplitPromptKind.DIALOGUE: content.prompt_bundle.dialogue.prompt_version,
            SplitPromptKind.ASSESSOR: content.prompt_bundle.assessment.prompt_version,
            SplitPromptKind.FINAL_DIALOGUE: (
                content.prompt_bundle.final_dialogue.prompt_version
            ),
        }[blueprint.key.prompt_kind]
        assert blueprint.prompt_version == expected


def test_candidate_blueprints_separate_prior_and_current_history_placeholders() -> None:
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)
    candidate = tuple(blueprint for blueprint in blueprints if blueprint.key.arm == "candidate")

    assert len(candidate) == 9
    for blueprint in candidate:
        placeholders = tuple(
            part.name for part in blueprint.parts if isinstance(part, MessageListPlaceholder)
        )
        assert placeholders.count("prior_chapter_transcripts") == 1
        assert placeholders.count("current_history") == 1


def test_blueprint_keys_cover_r4_ch3_and_all_r5_roles_exactly() -> None:
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)

    assert tuple(blueprint.key for blueprint in blueprints) == tuple(
        ArmPromptKey(arm, chapter_id, kind)
        for arm, chapter_ids in (
            ("baseline", ("SOME_DATE_YAJANG",)),
            (
                "candidate",
                ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"),
            ),
        )
        for chapter_id in chapter_ids
        for kind in (
            SplitPromptKind.DIALOGUE,
            SplitPromptKind.ASSESSOR,
            SplitPromptKind.FINAL_DIALOGUE,
        )
    )

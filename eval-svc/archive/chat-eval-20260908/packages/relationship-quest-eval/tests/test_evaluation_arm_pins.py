from __future__ import annotations

from relationship_quest_chat.adapters.content.file_source import FileContentSource

from relationship_quest_eval import cli as evaluation_cli
from relationship_quest_eval.donor_quest import donor_chapter, han_seoyun_quest
from relationship_quest_eval.paths import repo_root

REPO = repo_root()


def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")


def test_evaluation_arm_pins_match_the_quest_it_measures():
    """서빙과 평가가 같은 콘텐츠를 측정하는지 고정한다.

    `data/quests/han-seoyun-quest-v6.json`이 이제 `personaRevision`/챕터별
    `profileRevision`의 정본이고 서빙은 여기서 pin을 유도한다(§CLAUDE.md 8·15).
    반면 `evaluation/cli.py`의 `_r5_chapter_arm_context`/`_R5_CHAPTER_PROFILE_REVISIONS`는
    독립적으로 하드코딩된 사본이며 이 quest를 참조하지 않는다 — 누군가 새 프로필
    revision을 발행하고 quest를 그쪽으로 옮기면, 이 테스트 없이는 evaluation CLI가
    조용히 옛 콘텐츠로 Golden을 계속 돌리게 된다.

    `evaluation/cli.py`는 이 브랜치가 소유하지 않는 병행 세션 영역이라(읽기 전용
    import만 허용) `--character` 같은 일반화가 없다 — 현재 딱 `han-seoyun` 하나만
    pin한다. `wang-dagyeong`은 evaluation arm이 아직 다루지 않으므로 여기서 비교할
    pin이 없다(다른 wang-dagyeong 테스트들은 quest/pipeline 자체의 내적 일관성만
    검증한다 — 아래 `test_factory_builds_wang_pipeline_with_exact_persona_and_valid_profiles`
    참조).
    """

    source = _file_source()
    quest = han_seoyun_quest(source)
    for chapter_key in evaluation_cli._CHAPTER_MODEL_CONFIG_VERSIONS:
        binding = donor_chapter(source, chapter_key).binding
        arm = evaluation_cli._r5_chapter_arm_context(
            project_root=REPO,
            chapter_id=chapter_key,
            model_config_versions=evaluation_cli._CHAPTER_MODEL_CONFIG_VERSIONS[chapter_key],
        )
        assert arm.persona.revision == quest.persona_revision, (
            f"evaluation/cli.py's _r5_chapter_arm_context pins persona revision "
            f"{arm.persona.revision!r} for {chapter_key}, but "
            f"the archived Han quest declares personaRevision "
            f"{quest.persona_revision!r} — fix the persona literal in "
            "evaluation/cli.py's _r5_chapter_arm_context to match the quest (the quest "
            "is the serving source of truth; do not edit it to match evaluation)."
        )
        assert arm.r5_generation_context is not None
        resolved_profile_revision = arm.r5_generation_context.relationship_profile.revision
        assert resolved_profile_revision == binding.profile_revision, (
            f"evaluation/cli.py's _R5_CHAPTER_PROFILE_REVISIONS[{chapter_key!r}] "
            f"pins {resolved_profile_revision!r}, but "
            f"the archived Han quest declares profileRevision "
            f"{binding.profile_revision!r} for that chapter — fix "
            "evaluation/cli.py's _R5_CHAPTER_PROFILE_REVISIONS to match the quest (the "
            "quest is the serving source of truth; do not edit it to match evaluation)."
        )

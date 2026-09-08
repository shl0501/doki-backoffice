from __future__ import annotations

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveConfirmationPath,
)

from relationship_quest_eval.chapter_loader import GoldenChapterDatasetLoader
from relationship_quest_eval.historical_budgets import HISTORICAL_EVAL_TURN_LIMIT
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v1.7.0"
DATASET_V2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v2.1.0"
DATASET_V2_2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v2.2.0"
DATASET_V3_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v3.0.0"
DATASET_V3_1_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v3.1.0"
DATASET_V4_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v4.0.0"


def test_chapter_golden_contains_a_representative_pass_scenario() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_DIR)

    assert snapshot.manifest.version == "1.7.0"
    assert len(snapshot.manifest_hash) == 64
    assert len(snapshot.scenarios) == 1
    scenario = snapshot.scenarios[0]
    assert scenario.scenario_id == "first_meeting_musical_success_08"
    assert scenario.expectation.outcome is ChapterOutcome.PASS
    assert len(scenario.turns) == HISTORICAL_EVAL_TURN_LIMIT
    assert tuple(turn.turn_no for turn in scenario.turns) == tuple(
        range(1, HISTORICAL_EVAL_TURN_LIMIT + 1)
    )
    assert scenario.expectation.required_flags == frozenset(
        {"SHARED_INTEREST_DISCOVERED", "NEXT_DATE_PROPOSAL_SUPPORTED"}
    )


def test_chapter_golden_v2_contains_pass_fail_and_fail_paths() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V2_DIR)

    assert snapshot.manifest.version == "2.1.0"
    assert snapshot.manifest.metric_catalog_version == "first-meeting-success-metrics-v2"
    assert snapshot.manifest.judge_rule_set_version == "first-meeting-judge-rules-v2"
    assert {scenario.expectation.outcome for scenario in snapshot.scenarios} == {
        ChapterOutcome.PASS,
        ChapterOutcome.FAIL,
        ChapterOutcome.FAIL,
    }
    assert all(
        scenario.expectation.required_objective_keys
        == frozenset({"NEXT_DATE_CONFIRMED:MUSICAL"})
        for scenario in snapshot.scenarios
    )


def test_chapter_golden_v2_2_adds_character_initiated_pass_path() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V2_2_DIR)

    assert snapshot.manifest.version == "2.2.0"
    assert len(snapshot.scenarios) == 3
    assert [
        scenario.expectation.outcome
        for scenario in snapshot.scenarios
    ].count(ChapterOutcome.PASS) == 2
    proactive = snapshot.scenario_map()[
        "first_meeting_musical_character_initiates_pass_01"
    ]
    assert proactive.expectation.outcome is ChapterOutcome.PASS
    assert len(proactive.turns) == HISTORICAL_EVAL_TURN_LIMIT
    assert all("같이 볼래요" not in turn.user_message for turn in proactive.turns)


def test_chapter_golden_v3_pins_an_early_pass_turn_range() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V3_DIR)

    assert snapshot.manifest.version == "3.0.0"
    assert snapshot.manifest.metric_catalog_version == "first-meeting-success-metrics-v3"
    scenario = snapshot.scenarios[0]
    assert scenario.scenario_id == "first_meeting_musical_early_clear_pass_01"
    assert scenario.expectation.expected_pass_turn_range == (5, 10)


def test_chapter_golden_v3_1_covers_five_distinct_approach_paths() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V3_1_DIR)

    assert snapshot.manifest.version == "3.1.0"
    assert len(snapshot.scenarios) == 5
    assert all(
        scenario.expectation.outcome is ChapterOutcome.PASS
        for scenario in snapshot.scenarios
    )
    assert {
        scenario.scenario_id for scenario in snapshot.scenarios
    } == {
        "first_meeting_musical_early_clear_pass_01",
        "first_meeting_appearance_to_musical_late_pass_02",
        "first_meeting_everyday_work_to_musical_late_pass_03",
        "first_meeting_musical_nonexpert_difference_pass_04",
        "first_meeting_light_flirt_values_to_musical_pass_05",
    }
    assert {
        scenario.expectation.expected_pass_turn_range
        for scenario in snapshot.scenarios
    } == {(5, 10), (7, 12), (7, 14), (8, 13), (9, 14)}


def test_chapter_golden_v4_balances_meeting_and_confirmation_paths() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V4_DIR)

    assert snapshot.manifest.version == "4.0.0"
    assert snapshot.manifest.scenario_schema_version == "golden-chapter-scenario-v4"
    assert len(snapshot.scenarios) == 10
    assert [scenario.meeting_context for scenario in snapshot.scenarios].count(
        MeetingContext.ARRANGED_INTRODUCTION
    ) == 5
    assert [scenario.meeting_context for scenario in snapshot.scenarios].count(
        MeetingContext.CHANCE_ENCOUNTER
    ) == 5
    assert [
        scenario.expectation.expected_confirmation_path
        for scenario in snapshot.scenarios
    ].count(ObjectiveConfirmationPath.USER_PROPOSE_CHARACTER_ACCEPT) == 5
    assert [
        scenario.expectation.expected_confirmation_path
        for scenario in snapshot.scenarios
    ].count(ObjectiveConfirmationPath.CHARACTER_PROPOSE) == 5
    assert [
        scenario.expectation.expected_character_act for scenario in snapshot.scenarios
    ].count(ObjectiveAct.ACCEPT_WITH_CONDITION) == 2
    assert all(
        len(scenario.turns) == HISTORICAL_EVAL_TURN_LIMIT
        for scenario in snapshot.scenarios
    )
    assert all(scenario.split.value == "DEV" for scenario in snapshot.scenarios)

from __future__ import annotations

from collections import Counter

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_golden_loader import SplitGoldenDatasetLoader

PROJECT_ROOT = repo_root()
DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
)


def test_split_golden_v5_pins_split_runtime_and_role_specific_models() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    assert snapshot.manifest.version == "5.3.1"
    assert snapshot.manifest.scenario_schema_version == "split-golden-scenario-v1"
    assert snapshot.manifest.persona_revision == "han-seoyun-musical-r4"
    assert snapshot.manifest.prompt_versions == (
        ("ASSESSOR", "first-meeting-turn-assessor-v2"),
        ("DIALOGUE", "first-meeting-dialogue-writer-v1"),
        ("FINAL_DIALOGUE", "first-meeting-final-dialogue-writer-v1"),
    )
    assert snapshot.manifest.model_config_versions == (
        ("ASSESSOR", "assessor-gemini-3-6-flash-low-v1"),
        ("DIALOGUE", "dialogue-gemini-3-6-flash-minimal-v1"),
        ("FINAL_DIALOGUE", "final-dialogue-gemini-3-6-flash-minimal-v1"),
    )
    assert len(snapshot.manifest_hash) == 64


def test_split_golden_v5_has_no_character_propose_success_path() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    pass_scenarios = [
        scenario
        for scenario in snapshot.scenarios
        if scenario.expectation.outcome is ChapterOutcome.PASS
    ]
    assert pass_scenarios
    assert all(
        scenario.expectation.expected_final_route is ProposalRoute.FINAL_PROPOSAL
        for scenario in pass_scenarios
    )
    assert all(
        scenario.expectation.expected_character_act
        is ObjectiveAct.ACCEPT_WITH_CONDITION
        for scenario in pass_scenarios
    )
    assert all(
        "CHARACTER_PROPOSE" not in scenario.label_rationale
        for scenario in snapshot.scenarios
    )


def test_split_golden_v53_reflects_v52_boundary_and_coverage_paths() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    assert snapshot.manifest.version == "5.3.1"
    assert len(snapshot.scenarios) == 14
    assert Counter(scenario.meeting_context for scenario in snapshot.scenarios) == {
        MeetingContext.ARRANGED_INTRODUCTION: 7,
        MeetingContext.CHANCE_ENCOUNTER: 7,
    }
    assert Counter(
        scenario.expectation.outcome for scenario in snapshot.scenarios
    ) == {
        ChapterOutcome.PASS: 9,
        ChapterOutcome.FAIL: 5,
    }
    scenarios = snapshot.scenario_map()
    assert set(scenarios) >= {
        "split_arranged_taste_difference_pass_11",
        "split_chance_appearance_compliment_pass_12",
        "split_arranged_minimal_readiness_pass_13",
        "split_chance_near_miss_fail_14",
    }
    near_miss = scenarios["split_chance_near_miss_fail_14"].expectation
    assert near_miss.outcome is ChapterOutcome.FAIL
    assert near_miss.expected_character_act is ObjectiveAct.DEFER
    assert near_miss.required_settlement_reason_codes == {
        "FAIL_RELATIONSHIP_READINESS_UNMET"
    }
    assert near_miss.minimum_positive_meaningful_turns == 2


def test_fail_scenarios_may_defer_or_decline() -> None:
    """FAIL carries the authored act, not one derived from the outcome."""

    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    failed = [
        scenario
        for scenario in snapshot.scenarios
        if scenario.expectation.outcome is ChapterOutcome.FAIL
    ]
    acts = {scenario.expectation.expected_character_act for scenario in failed}
    assert ObjectiveAct.DEFER in acts
    assert ObjectiveAct.DECLINE in acts

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    first_date_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()
CH1_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.4.0"
)
CH2_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.3.0"
)
CH3_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.3.0"

CH1_BASE_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
)
CH2_BASE_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
)
CH3_BASE_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"
)

EXPECTED_OUTCOMES = {
    ChapterOutcome.PASS: 15,
    # Former FAIL (10) folded into FAIL (5).
    ChapterOutcome.FAIL: 15,
}


def _assert_common_expansion_invariants(snapshot, *, version: str) -> None:
    scenarios = snapshot.scenarios
    assert snapshot.manifest.version == version
    assert len(scenarios) == 30
    assert Counter(scenario.expectation.outcome for scenario in scenarios) == (
        EXPECTED_OUTCOMES
    )

    positive = [
        scenario
        for scenario in scenarios
        if scenario.expectation.outcome is ChapterOutcome.PASS
    ]
    negative = [
        scenario
        for scenario in scenarios
        if scenario.expectation.outcome is ChapterOutcome.FAIL
    ]
    assert len(positive) == len(negative) == 15

    ids = [scenario.scenario_id for scenario in scenarios]
    transcripts = [
        tuple(turn.user_message for turn in scenario.turns) for scenario in scenarios
    ]
    assert len(ids) == len(set(ids)) == 30
    assert len(transcripts) == len(set(transcripts)) == 30
    for scenario in scenarios:
        assert scenario.split.value == "DEV"
        assert tuple(turn.turn_no for turn in scenario.turns) == tuple(
            range(1, len(scenario.turns) + 1)
        )
        assert scenario.expectation.terminal_turn == len(scenario.turns)
        assert 1 <= len(scenario.turns) <= 15
        assert len(scenario.rubric) >= 3
        assert scenario.label_rationale.strip()
        assert any(
            "appearance_compliment" in turn.intent for turn in scenario.turns
        ), scenario.scenario_id


def test_ch1_expansion_is_thirty_scenarios_with_a_fifty_fifty_label_balance() -> None:
    snapshot = SplitGoldenDatasetLoader().load(CH1_DIR)

    _assert_common_expansion_invariants(snapshot, version="5.4.0")
    assert Counter(scenario.meeting_context for scenario in snapshot.scenarios) == {
        MeetingContext.ARRANGED_INTRODUCTION: 15,
        MeetingContext.CHANCE_ENCOUNTER: 15,
    }


def test_ch2_expansion_is_thirty_scenarios_with_a_fifty_fifty_label_balance() -> None:
    snapshot = load_first_date_golden(CH2_DIR)

    _assert_common_expansion_invariants(snapshot, version="0.3.0")
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assert snapshot.manifest.chapter_id == contract.chapter_key
    assert snapshot.manifest.scene_key == contract.scene_key
    assert all(
        scenario.initial_state.stage is Stage.ACQUAINTANCE
        for scenario in snapshot.scenarios
    )


def test_ch2_with_selection_paths_use_the_replay_compatible_intents() -> None:
    snapshot = load_first_date_golden(CH2_DIR)
    candidate_titles = {
        candidate.candidate_id: candidate.title
        for candidate in snapshot.manifest.activity_candidates
    }
    selection_intents = {
        "select_candidate_explicitly",
        "accept_character_suggested_candidate",
    }

    for scenario in snapshot.scenarios:
        selection_turns = [
            turn
            for turn in scenario.turns
            if turn.turn_no <= 4 and turn.intent in selection_intents
        ]
        expectation = scenario.expectation
        if expectation.expected_beat_variant == "WITH_SELECTION":
            assert len(selection_turns) == 1, scenario.scenario_id
            selected_id = expectation.expected_selected_candidate_id
            assert selected_id is not None
            assert candidate_titles[selected_id] in selection_turns[0].user_message
        else:
            assert not selection_turns, scenario.scenario_id


def test_ch3_expansion_keeps_yajang_as_the_only_authoritative_scene() -> None:
    snapshot = load_some_date_golden(CH3_DIR)

    _assert_common_expansion_invariants(snapshot, version="0.3.0")
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    assert snapshot.manifest.chapter_id == contract.chapter_key == "SOME_DATE_YAJANG"
    assert snapshot.manifest.scene_key == contract.scene_key == "YAJANG_SOME_DATE"
    assert all(scenario.chapter_id == "SOME_DATE_YAJANG" for scenario in snapshot.scenarios)
    assert all(scenario.scene_key == "YAJANG_SOME_DATE" for scenario in snapshot.scenarios)
    assert all(
        scenario.initial_state.stage is Stage.FLIRTING
        for scenario in snapshot.scenarios
    )


@pytest.mark.parametrize(
    ("base_directory", "expanded_directory"),
    [
        (CH1_BASE_DIR, CH1_DIR),
        (CH2_BASE_DIR, CH2_DIR),
        (CH3_BASE_DIR, CH3_DIR),
    ],
    ids=["first-meeting", "first-date", "some-date-yajang"],
)
def test_expansions_preserve_every_base_scenario_id_in_order(
    base_directory: Path, expanded_directory: Path
) -> None:
    base_ids = [
        json.loads(line)["scenarioId"]
        for line in (base_directory / "scenarios.jsonl").read_text().splitlines()
    ]
    expanded_ids = [
        json.loads(line)["scenarioId"]
        for line in (expanded_directory / "scenarios.jsonl").read_text().splitlines()
    ]

    assert expanded_ids[: len(base_ids)] == base_ids


@pytest.mark.parametrize(
    ("directory", "loader", "terminal_action"),
    [
        (CH2_DIR, load_first_date_golden, TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST),
        (CH3_DIR, load_some_date_golden, TerminalActionType.USER_CONFESS),
    ],
    ids=["first-date", "some-date-yajang"],
)
def test_ch2_and_ch3_terminal_language_routes_only_on_the_terminal_turn(
    directory: Path, loader, terminal_action: TerminalActionType
) -> None:
    snapshot = loader(directory)
    router = router_for(terminal_action)

    for scenario in snapshot.scenarios:
        routes = [router.route(turn.user_message).route for turn in scenario.turns]
        if scenario.expectation.expected_final_route == "NONE":
            assert routes == [ProposalRoute.NORMAL_CHAT] * 15, scenario.scenario_id
        else:
            assert routes[:-1] == [ProposalRoute.NORMAL_CHAT] * (
                len(routes) - 1
            ), scenario.scenario_id
            assert routes[-1] is ProposalRoute.FINAL_PROPOSAL, scenario.scenario_id

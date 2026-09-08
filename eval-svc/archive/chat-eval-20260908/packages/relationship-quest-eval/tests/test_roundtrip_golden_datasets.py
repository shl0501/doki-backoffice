from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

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
    FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    SOME_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()
CH1_DIR = PROJECT_ROOT / "data/evaluation/core-split-chapter-golden-v5.5.0"
CH2_DIR = PROJECT_ROOT / "data/evaluation/core-first-date-golden-v0.4.0"
CH3_DIR = PROJECT_ROOT / "data/evaluation/core-some-date-golden-v0.4.0"

EXPECTED_OUTCOMES = {
    ChapterOutcome.PASS: 15,
    # Former FAIL (10) folded into FAIL (5).
    ChapterOutcome.FAIL: 15,
}
DATASET_CASES = (
    (
        "first-meeting",
        CH1_DIR,
        lambda path: SplitGoldenDatasetLoader().load(path),
        "5.5.0",
        SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        277,
    ),
    (
        "first-date",
        CH2_DIR,
        load_first_date_golden,
        "0.4.0",
        FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        332,
    ),
    (
        "some-date-yajang",
        CH3_DIR,
        load_some_date_golden,
        "0.4.0",
        SOME_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        314,
    ),
)


@pytest.mark.parametrize(
    ("name", "directory", "load", "version", "schema_version", "turn_count"),
    DATASET_CASES,
    ids=[case[0] for case in DATASET_CASES],
)
def test_roundtrip_golden_datasets_are_complete_and_balanced(
    name: str,
    directory: Path,
    load: Any,
    version: str,
    schema_version: str,
    turn_count: int,
) -> None:
    del name
    snapshot = load(directory)

    assert snapshot.manifest.version == version
    assert snapshot.manifest.scenario_schema_version == schema_version
    assert len(snapshot.scenarios) == 30
    assert sum(len(scenario.turns) for scenario in snapshot.scenarios) == turn_count
    assert Counter(scenario.expectation.outcome for scenario in snapshot.scenarios) == (
        EXPECTED_OUTCOMES
    )

    scenario_ids = [scenario.scenario_id for scenario in snapshot.scenarios]
    roundtrip_transcripts: list[tuple[tuple[str, str], ...]] = []
    assert len(scenario_ids) == len(set(scenario_ids)) == 30

    for scenario in snapshot.scenarios:
        assert any(
            marker in turn.intent
            for turn in scenario.turns
            for marker in ("appearance", "style_compliment")
        ), (
            scenario.scenario_id
        )
        assert any(
            marker in turn.user_message
            for turn in scenario.turns
            for marker in (
                "예쁘",
                "예뻐",
                "멋지",
                "멋져",
                "잘 어울",
                "잘 받",
                "눈에 들어",
                "인상적",
            )
        ), scenario.scenario_id
        transcript: list[tuple[str, str]] = []
        for turn in scenario.turns:
            contract = turn.response_contract
            assert contract is not None, (scenario.scenario_id, turn.turn_no)
            assert contract.reference_message.strip()
            assert contract.required_meanings
            assert contract.forbidden_meanings
            assert all(
                "다음 사용자 발화의" not in meaning.description
                and "자연스럽게 성립하도록" not in meaning.description
                for meaning in contract.required_meanings
            ), (scenario.scenario_id, turn.turn_no)
            transcript.append((turn.user_message, contract.reference_message))
        roundtrip_transcripts.append(tuple(transcript))

    assert len(roundtrip_transcripts) == len(set(roundtrip_transcripts)) == 30


def test_all_chapters_keep_an_overall_fifty_fifty_positive_negative_balance() -> None:
    snapshots = (
        SplitGoldenDatasetLoader().load(CH1_DIR),
        load_first_date_golden(CH2_DIR),
        load_some_date_golden(CH3_DIR),
    )
    outcomes = [
        scenario.expectation.outcome
        for snapshot in snapshots
        for scenario in snapshot.scenarios
    ]

    assert len(outcomes) == 90
    assert outcomes.count(ChapterOutcome.PASS) == 45
    assert outcomes.count(ChapterOutcome.FAIL) == 45


def test_first_meeting_roundtrips_keep_context_balance() -> None:
    snapshot = SplitGoldenDatasetLoader().load(CH1_DIR)

    assert Counter(scenario.meeting_context for scenario in snapshot.scenarios) == {
        MeetingContext.ARRANGED_INTRODUCTION: 15,
        MeetingContext.CHANCE_ENCOUNTER: 15,
    }


def test_first_date_roundtrips_use_replay_compatible_selection_intents() -> None:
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

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assert snapshot.manifest.chapter_id == contract.chapter_key
    assert snapshot.manifest.scene_key == contract.scene_key
    assert all(
        scenario.initial_state.stage is Stage.ACQUAINTANCE
        for scenario in snapshot.scenarios
    )


@pytest.mark.parametrize(
    ("directory", "load", "terminal_action"),
    [
        (CH2_DIR, load_first_date_golden, TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST),
        (CH3_DIR, load_some_date_golden, TerminalActionType.USER_CONFESS),
    ],
    ids=["first-date", "some-date-yajang"],
)
def test_later_chapter_roundtrips_route_only_on_the_terminal_turn(
    directory: Path,
    load: Any,
    terminal_action: TerminalActionType,
) -> None:
    snapshot = load(directory)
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


def test_some_date_roundtrips_are_all_yajang_drinking_scenes() -> None:
    snapshot = load_some_date_golden(CH3_DIR)
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    yajang_scene_words = {
        "야장",
        "야외",
        "밤공기",
        "거리 소리",
        "바람",
        "옆 테이블",
        "스트링 라이트",
    }
    drinking_words = {
        "술",
        "소주",
        "맥주",
        "막걸리",
        "하이볼",
        "잔",
        "마시",
        "원샷",
    }

    assert snapshot.manifest.chapter_id == contract.chapter_key == "SOME_DATE_YAJANG"
    assert snapshot.manifest.scene_key == contract.scene_key == "YAJANG_SOME_DATE"
    for scenario in snapshot.scenarios:
        assert scenario.chapter_id == "SOME_DATE_YAJANG"
        assert scenario.scene_key == "YAJANG_SOME_DATE"
        assert scenario.initial_state.stage is Stage.FLIRTING
        transcript = " ".join(
            text
            for turn in scenario.turns
            for text in (
                turn.user_message,
                turn.response_contract.reference_message,
            )
            if turn.response_contract is not None
        )
        assert any(word in transcript for word in yajang_scene_words), (
            scenario.scenario_id
        )
        assert any(word in transcript for word in drinking_words), (
            scenario.scenario_id
        )

from __future__ import annotations

import json
from collections import Counter

from relationship_quest_chat.domain.chapter.confess_router import ConfessRouter
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute

from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import load_some_date_golden

PROJECT_ROOT = repo_root()
V02_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"
V03_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.3.0"


def test_some_date_v03_loads_thirty_balanced_scenarios() -> None:
    snapshot = load_some_date_golden(V03_DIR)

    assert snapshot.manifest.version == "0.3.0"
    assert len(snapshot.scenarios) == 30
    assert Counter(scenario.expectation.outcome.value for scenario in snapshot.scenarios) == {
        "PASS": 15,
        # Former HOLD (10) folded into FAIL (5).
        "FAIL": 15,
    }


def test_some_date_v03_preserves_the_v02_scenario_ids_in_order() -> None:
    original = [
        json.loads(line)["scenarioId"]
        for line in (V02_DIR / "scenarios.jsonl").read_text().splitlines()
    ]
    expanded = [
        json.loads(line)["scenarioId"]
        for line in (V03_DIR / "scenarios.jsonl").read_text().splitlines()
    ]

    assert expanded[: len(original)] == original
    assert len(expanded) - len(original) == 18


def test_some_date_v03_routes_only_authored_terminal_confessions() -> None:
    snapshot = load_some_date_golden(V03_DIR)
    router = ConfessRouter()

    for scenario in snapshot.scenarios:
        for turn in scenario.turns:
            actual = router.route(turn.user_message).route
            is_terminal_confession = (
                scenario.expectation.expected_final_route == "CONFESS"
                and turn.turn_no == scenario.expectation.terminal_turn
            )
            expected = (
                ProposalRoute.FINAL_PROPOSAL
                if is_terminal_confession
                else ProposalRoute.NORMAL_CHAT
            )
            assert actual is expected, (scenario.scenario_id, turn.turn_no, turn.user_message)

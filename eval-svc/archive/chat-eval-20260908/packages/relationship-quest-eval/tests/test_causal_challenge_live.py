from __future__ import annotations

from types import SimpleNamespace

import pytest
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.causal_challenge_live import (
    FirstMeetingCausalChallengeRunner,
    causal_challenge_provider_call_budget,
    diagnose_causal_challenge_routes,
)


def _scenario(*, terminal_message: str):
    turns = (
        SimpleNamespace(turn_no=1, user_message="오늘 대화 즐거웠어요."),
        SimpleNamespace(turn_no=2, user_message=terminal_message),
    )
    return SimpleNamespace(
        scenario_id="route_probe_01",
        chapter_id="FIRST_MEETING_CAFE",
        turns=turns,
        expectation=SimpleNamespace(
            outcome=ChapterOutcome.PASS,
            expected_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        rubric=("terminal surface robustness",),
    )


def test_router_miss_remains_an_executable_diagnostic_not_a_loader_precondition() -> None:
    scenario = _scenario(
        terminal_message="다음에 저랑 같이 뮤지컬 보러 가실래여? 더 얘기하고 싶어서요"
    )

    diagnostics = diagnose_causal_challenge_routes(scenario)

    assert diagnostics[-1].expected_route.value == "FINAL_PROPOSAL"
    assert diagnostics[-1].observed_route.value == "NORMAL_CHAT"
    assert diagnostics[-1].matches is False


def test_budget_uses_authored_final_contract_even_when_current_router_misses() -> None:
    scenario = _scenario(
        terminal_message="다음에 저랑 같이 뮤지컬 보러 가실래여? 더 얘기하고 싶어서요"
    )

    assert causal_challenge_provider_call_budget(scenario).as_dict() == {
        "normalDialogue": 1,
        "assessment": 1,
        "finalDialogue": 1,
        "baseProviderCalls": 3,
        "maximumProviderCallsWithRepair": 6,
    }


@pytest.mark.parametrize(
    ("actual_terminal_turn", "expected_status"),
    [(2, "PASS"), (None, "FAIL")],
)
def test_challenge_envelope_keeps_terminal_route_non_compensable(
    actual_terminal_turn: int | None,
    expected_status: str,
) -> None:
    scenario = _scenario(terminal_message="다음에 같이 뮤지컬 보러 가실래요?")
    settlement = SimpleNamespace(
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        metrics=SimpleNamespace(terminal_blockers=()),
        reason_codes=(),
    )
    chapter = SimpleNamespace(
        settlement=settlement,
        final_proposal=(
            SimpleNamespace(turn_no=actual_terminal_turn)
            if actual_terminal_turn is not None
            else None
        ),
    )
    runner = object.__new__(FirstMeetingCausalChallengeRunner)

    evaluation = runner._evaluate(scenario, chapter)

    assert evaluation["goldenStatus"] == expected_status
    assert evaluation["terminalRouteMatch"] is (actual_terminal_turn == 2)

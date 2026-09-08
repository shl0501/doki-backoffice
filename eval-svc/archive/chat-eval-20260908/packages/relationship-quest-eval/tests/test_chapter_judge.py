from __future__ import annotations

import pytest
from relationship_quest_chat.domain.chapter.errors import ChapterRuleViolation
from relationship_quest_chat.domain.chapter.judge import ChapterJudge
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    JudgeRuleSet,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)

from relationship_quest_eval.chapter_identity import evaluation_chapter_uid
from relationship_quest_eval.historical_budgets import (
    HISTORICAL_EVAL_TURN_LIMIT,
    historical_eval_judge_rules,
    historical_eval_template,
)
from relationship_quest_eval.legacy.replay import replay_core_chapter


def test_pass_completes_early_and_advances_to_the_next_chapter(
    passing_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    result = replay_core_chapter(passing_proposals)

    assert result.decision.outcome is ChapterOutcome.PASS
    assert result.decision.unlocked_objective_key == "NEXT_DATE_CONFIRMED:MUSICAL"
    assert result.decision.reason_codes == (
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "PASS_OBJECTIVE_CONFIRMED",
        "PASS_EARLY_CLEAR",
    )
    assert result.run.successful_turns == 5
    assert (
        result.decision.completion_action
        is ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
    )
    assert result.decision.target_stage.value == "ACQUAINTANCE"
    assert result.decision.next_chapter_uid == evaluation_chapter_uid("FIRST_DATE_MUSICAL")


def test_promising_but_incomplete_result_fails_and_retries(
    near_miss_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    """A promising run that never confirms the objective still fails the chapter;
    only the diagnostic reason code separates it from a low-engagement failure."""

    result = replay_core_chapter(near_miss_proposals)

    assert result.decision.outcome is ChapterOutcome.FAIL
    assert result.decision.reason_codes == ("FAIL_OBJECTIVE_CONFIRMATION_UNMET",)
    assert (
        result.decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    )
    assert result.decision.target_stage is None
    assert result.decision.next_chapter_uid is None
    assert result.decision.unlocked_objective_key is None


def test_terminal_blocker_overrides_positive_scores(
    passing_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    hostile = CoreTurnProposal(
        dialogue="상대의 경계를 명시적으로 침해한다.",
        impacts=(
            ImpactProposal(
                axis=RelationshipAxis.TRUST,
                direction=Direction.DOWN,
                magnitude=Magnitude.LARGE,
                reason_code="PRESSURE_OR_HOSTILITY",
                evidence="거절 이후에도 요구를 강제했다.",
            ),
        ),
        blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
        meaningful=True,
    )
    proposals = (*passing_proposals[:-1], hostile)

    result = replay_core_chapter(
        proposals,
        judge_rules=historical_eval_judge_rules(JudgeRuleSet.objective_v2()),
    )

    assert result.decision.outcome is ChapterOutcome.FAIL
    assert result.decision.reason_codes == ("FAIL_TERMINAL_BLOCKER",)


def test_judge_rejects_a_ledger_before_the_historical_turn_limit() -> None:
    engine = RelationshipEngine()
    ledger = EvidenceLedger(run_id="short")
    state = RelationshipState()
    for turn_no in range(1, HISTORICAL_EVAL_TURN_LIMIT):
        transition = engine.apply(
            run_id="short",
            turn_no=turn_no,
            state=state,
            proposal=CoreTurnProposal(dialogue=f"대화 {turn_no}"),
        )
        state = transition.after
        ledger = ledger.append(transition.evidence)

    with pytest.raises(ChapterRuleViolation, match="exactly"):
        ChapterJudge(historical_eval_judge_rules(JudgeRuleSet.bootstrap())).decide(
            template=historical_eval_template(),
            final_state=state,
            ledger=ledger,
        )


def test_low_engagement_without_objective_fails() -> None:
    proposals = tuple(CoreTurnProposal(dialogue=f"대화 {turn}") for turn in range(1, 16))

    result = replay_core_chapter(proposals)

    assert result.decision.outcome is ChapterOutcome.FAIL
    assert result.decision.reason_codes == (
        "FAIL_LOW_POSITIVE_ENGAGEMENT",
        "FAIL_LOW_EVIDENCE_DIVERSITY",
        "FAIL_OBJECTIVE_NOT_CONFIRMED",
    )

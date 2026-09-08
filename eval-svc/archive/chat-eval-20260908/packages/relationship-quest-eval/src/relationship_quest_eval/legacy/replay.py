from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.domain.chapter.errors import ChapterRuleViolation
from relationship_quest_chat.domain.chapter.judge import ChapterJudge
from relationship_quest_chat.domain.chapter.models import (
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
    ChapterStatus,
    CoreChapterRun,
    CoreChapterTemplate,
    JudgeDecision,
    JudgeRuleSet,
)
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import ObjectiveEventLedger
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import CoreTurnProposal, RelationshipState
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.historical_budgets import (
    historical_eval_judge_rules,
    historical_eval_template,
)


@dataclass(frozen=True, slots=True)
class CoreReplayResult:
    run: CoreChapterRun
    initial_state: RelationshipState
    final_state: RelationshipState
    ledger: EvidenceLedger
    objective_ledger: ObjectiveEventLedger
    decision: JudgeDecision


def replay_core_chapter(
    proposals: tuple[CoreTurnProposal, ...],
    *,
    run_id: str = "core-replay",
    initial_state: RelationshipState | None = None,
    template: CoreChapterTemplate | None = None,
    relationship_rules: RelationshipRuleSet | None = None,
    judge_rules: JudgeRuleSet | None = None,
    user_messages: tuple[str, ...] | None = None,
) -> CoreReplayResult:
    # Legacy evaluation replay of historical Golden proposals. These transcripts
    # were authored under the historical eval budget, so replay them there rather
    # than against the current serving limit.
    chapter_template = template or historical_eval_template()
    active_judge_rules = judge_rules or historical_eval_judge_rules(JudgeRuleSet.bootstrap())
    state = initial_state or RelationshipState()
    if state.stage is not chapter_template.entry_stage:
        raise ChapterRuleViolation("CORE_ENTRY_STAGE_MISMATCH")
    early_clear_enabled = (
        active_judge_rules.chapter_outcome_evaluator_version
        == CHAPTER_OUTCOME_EVALUATOR_VERSION_V3
    )
    if not proposals or len(proposals) > chapter_template.turn_limit:
        raise ChapterRuleViolation(
            f"core replay requires 1 to {chapter_template.turn_limit} proposals"
        )
    if not early_clear_enabled and len(proposals) != chapter_template.turn_limit:
        raise ChapterRuleViolation(
            f"core replay requires exactly {chapter_template.turn_limit} proposals"
        )
    if user_messages is not None and len(user_messages) != len(proposals):
        raise ChapterRuleViolation(
            "core replay requires one user message per proposal"
        )

    run = CoreChapterRun(run_id=run_id, template=chapter_template)
    ledger = EvidenceLedger(run_id=run_id)
    objective_ledger = ObjectiveEventLedger(run_id=run_id)
    engine = RelationshipEngine(relationship_rules)
    objective_engine = ObjectiveEventEngine()
    judge = ChapterJudge(active_judge_rules)
    decision: JudgeDecision | None = None
    for turn_no, proposal in enumerate(proposals, start=1):
        transition = engine.apply(
            run_id=run_id,
            turn_no=turn_no,
            state=state,
            proposal=proposal,
        )
        state = transition.after
        ledger = ledger.append(transition.evidence)
        objective_ledger = objective_engine.apply(
            run_id=run_id,
            turn_no=turn_no,
            ledger=objective_ledger,
            candidates=proposal.objective_event_candidates,
            user_message=(
                user_messages[turn_no - 1]
                if user_messages is not None
                else f"replay user turn {turn_no}"
            ),
            character_dialogue=proposal.dialogue,
        )
        run = replace(run, successful_turns=turn_no)
        decision = judge.try_early_pass(
            template=chapter_template,
            final_state=state,
            ledger=ledger,
            objective_ledger=objective_ledger,
        )
        if decision is not None:
            break

    if decision is None:
        if run.successful_turns != chapter_template.turn_limit:
            raise ChapterRuleViolation(
                "core replay ended before the turn limit without an early PASS"
            )
        decision = judge.decide(
            template=chapter_template,
            final_state=state,
            ledger=ledger,
            objective_ledger=objective_ledger,
        )
    run = replace(
        run,
        status=ChapterStatus.COMPLETED,
        outcome=decision.outcome,
        decision_digest=decision.digest,
    )
    return CoreReplayResult(
        run=run,
        initial_state=initial_state or RelationshipState(),
        final_state=state,
        ledger=ledger,
        objective_ledger=objective_ledger,
        decision=decision,
    )

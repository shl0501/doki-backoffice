from __future__ import annotations

import pytest
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    ChapterStatus,
    CoreChapterRun,
    CoreChapterTemplate,
    JudgeDecision,
    JudgeMetrics,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    RelationshipAxis,
    RelationshipState,
)

from relationship_quest_eval.legacy.in_memory import (
    ConcurrentStateChange,
    InMemoryCoreRunRepository,
)
from relationship_quest_eval.legacy.repository import CoreRunSnapshot


def test_commit_turn_is_atomic_and_version_checked() -> None:
    run_id = "repository-run"
    state = RelationshipState()
    repository = InMemoryCoreRunRepository()
    repository.create(
        CoreRunSnapshot(
            run=CoreChapterRun(run_id=run_id, template=CoreChapterTemplate.bootstrap()),
            state=state,
            ledger=EvidenceLedger(run_id=run_id),
        )
    )
    transition = RelationshipEngine().apply(
        run_id=run_id,
        turn_no=1,
        state=state,
        proposal=CoreTurnProposal(dialogue="첫 대화"),
    )

    committed = repository.commit_turn(run_id, transition, expected_state_version=0)

    assert committed.run.successful_turns == 1
    assert committed.state.version == 1
    assert len(committed.ledger.records) == 1
    with pytest.raises(ConcurrentStateChange):
        repository.commit_turn(run_id, transition, expected_state_version=0)


def test_repository_can_complete_an_early_pass() -> None:
    run_id = "repository-early-pass"
    template = CoreChapterTemplate.bootstrap()
    state = RelationshipState()
    repository = InMemoryCoreRunRepository()
    repository.create(
        CoreRunSnapshot(
            run=CoreChapterRun(run_id=run_id, template=template),
            state=state,
            ledger=EvidenceLedger(run_id=run_id),
        )
    )
    transition = RelationshipEngine().apply(
        run_id=run_id,
        turn_no=1,
        state=state,
        proposal=CoreTurnProposal(dialogue="첫 대화"),
    )
    repository.commit_turn(run_id, transition, expected_state_version=0)
    decision = JudgeDecision(
        outcome=ChapterOutcome.PASS,
        reason_codes=("PASS_EARLY_CLEAR",),
        metrics=JudgeMetrics(
            scores=tuple((axis, 0) for axis in RelationshipAxis),
            positive_meaningful_turns=4,
            distinct_positive_reasons=("A", "B"),
            flags=(),
            objective_keys=(template.objective_key,),
            objective_ledger_digest="digest",
            terminal_blockers=(),
        ),
        objective_key=template.objective_key,
        unlocked_objective_key=template.objective_key,
        completion_action=ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        target_stage=template.pass_target_stage,
            next_chapter_uid=template.next_chapter_uid,
        digest="decision-digest",
    )

    completed = repository.complete(run_id, decision)

    assert completed.run.status is ChapterStatus.COMPLETED
    assert completed.run.successful_turns == 1

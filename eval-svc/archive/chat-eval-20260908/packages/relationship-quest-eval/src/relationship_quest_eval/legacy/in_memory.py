from __future__ import annotations

from dataclasses import replace
from threading import RLock

from relationship_quest_chat.domain.chapter.errors import ChapterRuleViolation
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    JudgeDecision,
)
from relationship_quest_chat.domain.relationship.models import RelationshipTransition

from relationship_quest_eval.legacy.repository import CoreRunSnapshot


class ConcurrentStateChange(RuntimeError):
    """Raised when a caller tries to overwrite a newer relationship state."""


class InMemoryCoreRunRepository:
    """Atomic development adapter; replaceable with a database without changing the core."""

    def __init__(self) -> None:
        self._items: dict[str, CoreRunSnapshot] = {}
        self._lock = RLock()

    def create(self, snapshot: CoreRunSnapshot) -> None:
        with self._lock:
            if snapshot.run.run_id in self._items:
                raise ChapterRuleViolation("run_id already exists")
            if snapshot.run.successful_turns != len(snapshot.ledger.records):
                raise ChapterRuleViolation("run turn count and ledger length differ")
            if snapshot.run.run_id != snapshot.ledger.run_id:
                raise ChapterRuleViolation("run_id and ledger run_id differ")
            self._items[snapshot.run.run_id] = snapshot

    def get(self, run_id: str) -> CoreRunSnapshot:
        with self._lock:
            try:
                return self._items[run_id]
            except KeyError as error:
                raise KeyError(f"unknown run_id: {run_id}") from error

    def commit_turn(
        self,
        run_id: str,
        transition: RelationshipTransition,
        *,
        expected_state_version: int,
    ) -> CoreRunSnapshot:
        with self._lock:
            current = self.get(run_id)
            if current.run.status is not ChapterStatus.ACTIVE:
                raise ChapterRuleViolation("only an active run can accept a turn")
            if current.state.version != expected_state_version:
                raise ConcurrentStateChange("relationship state version changed")
            if transition.before != current.state:
                raise ConcurrentStateChange("transition was not built from current state")
            next_ledger = current.ledger.append(transition.evidence)
            next_turn = current.run.successful_turns + 1
            next_run = replace(current.run, successful_turns=next_turn)
            snapshot = CoreRunSnapshot(
                run=next_run,
                state=transition.after,
                ledger=next_ledger,
            )
            self._items[run_id] = snapshot
            return snapshot

    def complete(self, run_id: str, decision: JudgeDecision) -> CoreRunSnapshot:
        with self._lock:
            current = self.get(run_id)
            if current.run.status is not ChapterStatus.ACTIVE:
                raise ChapterRuleViolation("only an active run can be completed")
            if current.run.successful_turns != current.run.template.turn_limit:
                if (
                    current.run.successful_turns < 1
                    or decision.outcome is not ChapterOutcome.PASS
                ):
                    raise ChapterRuleViolation(
                        "only PASS may complete before the turn limit"
                    )
            completed_run = replace(
                current.run,
                status=ChapterStatus.COMPLETED,
                outcome=decision.outcome,
                decision_digest=decision.digest,
            )
            snapshot = replace(current, run=completed_run)
            self._items[run_id] = snapshot
            return snapshot

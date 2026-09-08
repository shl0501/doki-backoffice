from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.domain.chapter.models import CoreChapterRun, JudgeDecision
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    RelationshipState,
    RelationshipTransition,
)


@dataclass(frozen=True, slots=True)
class CoreRunSnapshot:
    run: CoreChapterRun
    state: RelationshipState
    ledger: EvidenceLedger


class CoreRunRepository(Protocol):
    def create(self, snapshot: CoreRunSnapshot) -> None: ...

    def get(self, run_id: str) -> CoreRunSnapshot: ...

    def commit_turn(
        self,
        run_id: str,
        transition: RelationshipTransition,
        *,
        expected_state_version: int,
    ) -> CoreRunSnapshot: ...

    def complete(self, run_id: str, decision: JudgeDecision) -> CoreRunSnapshot: ...

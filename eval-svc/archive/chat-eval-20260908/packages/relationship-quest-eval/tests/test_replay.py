from __future__ import annotations

import pytest
from relationship_quest_chat.domain.chapter.errors import ChapterRuleViolation
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    RelationshipState,
    Stage,
)

from relationship_quest_eval.legacy.replay import replay_core_chapter


def test_same_inputs_produce_same_state_evidence_and_decision(
    passing_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    first = replay_core_chapter(passing_proposals, run_id="deterministic")
    second = replay_core_chapter(passing_proposals, run_id="deterministic")

    assert first == second
    assert first.run.status is ChapterStatus.COMPLETED
    assert first.run.successful_turns == 5
    assert len(first.ledger.records) == 5
    assert first.final_state.stage is Stage.STRANGER


def test_replay_rejects_an_incomplete_partial_run_without_early_pass() -> None:
    proposals = tuple(CoreTurnProposal(dialogue=f"대화 {turn}") for turn in range(1, 15))

    with pytest.raises(ChapterRuleViolation, match="without an early PASS"):
        replay_core_chapter(proposals)


def test_replay_accepts_only_the_turns_needed_for_an_early_pass(
    passing_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    result = replay_core_chapter(passing_proposals[:5])

    assert result.run.successful_turns == 5
    assert len(result.ledger.records) == 5


def test_core_chapter_rejects_wrong_entry_stage(
    passing_proposals: tuple[CoreTurnProposal, ...],
) -> None:
    with pytest.raises(ChapterRuleViolation, match="CORE_ENTRY_STAGE_MISMATCH"):
        replay_core_chapter(
            passing_proposals,
            initial_state=RelationshipState(stage=Stage.ACQUAINTANCE),
        )

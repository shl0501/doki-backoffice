from __future__ import annotations

import pytest
from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventCandidate,
)
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Magnitude,
    RelationshipAxis,
)
from tests.support.proposals import impact


class ExternalCallSentinel:
    """Shared fail-fast double for Phase 2 local-only evaluation tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def forbidden(self, name: str):
        def _fail(*args: object, **kwargs: object) -> None:
            self.calls.append((name, args, kwargs))
            raise AssertionError(f"external call forbidden during local evaluation: {name}")

        return _fail


@pytest.fixture
def external_call_sentinel() -> ExternalCallSentinel:
    return ExternalCallSentinel()


def no_op(turn_no: int) -> CoreTurnProposal:
    return CoreTurnProposal(dialogue=f"자유 대화 {turn_no}")


@pytest.fixture
def passing_proposals() -> tuple[CoreTurnProposal, ...]:
    axis = RelationshipAxis
    meaningful = (
        CoreTurnProposal(
            dialogue="뮤지컬을 좋아한다는 공통점을 발견한다.",
            impacts=(
                impact(axis.FAMILIARITY, "SHARED_INTEREST"),
                impact(axis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="취향을 존중하며 궁금한 점을 묻는다.",
            impacts=(
                impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),
                impact(axis.COMFORT, "RESPECTFUL_CURIOSITY"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="상대의 이야기에 공감한다.",
            impacts=(
                impact(axis.TRUST, "EMPATHETIC_RESPONSE"),
                impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="서로 편안하게 농담을 주고받는다.",
            impacts=(
                impact(axis.COMFORT, "PLAYFUL_BANTER"),
                impact(axis.ATTRACTION, "PLAYFUL_BANTER"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="그럼 다음에는 저랑 소극장 뮤지컬 같이 보러 가요.",
            impacts=(
                impact(axis.FAMILIARITY, "THOUGHTFUL_PROPOSAL"),
                impact(axis.ATTRACTION, "THOUGHTFUL_PROPOSAL"),
            ),
            flag_candidates=frozenset({"NEXT_DATE_PROPOSAL_SUPPORTED"}),
            objective_event_candidates=(
                ObjectiveEventCandidate(
                    activity=ObjectiveActivity.MUSICAL,
                    act=ObjectiveAct.PROPOSE,
                    actor=ObjectiveActor.CHARACTER,
                    evidence="저랑 소극장 뮤지컬 같이 보러 가요",
                ),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="자신의 경험도 솔직하게 나눈다.",
            impacts=(
                impact(axis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(axis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="부담스럽지 않은 칭찬을 건넨다.",
            impacts=(
                impact(
                    axis.ATTRACTION,
                    "GENERIC_COMPLIMENT",
                    magnitude=Magnitude.SMALL,
                ),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="앞선 농담을 자연스럽게 이어간다.",
            impacts=(impact(axis.ATTRACTION, "PLAYFUL_BANTER"),),
            meaningful=True,
        ),
    )
    return (*meaningful, *(no_op(turn_no) for turn_no in range(9, 16)))


@pytest.fixture
def near_miss_proposals() -> tuple[CoreTurnProposal, ...]:
    axis = RelationshipAxis
    meaningful = (
        CoreTurnProposal(
            dialogue="공통 취향을 발견한다.",
            impacts=(impact(axis.COMFORT, "SHARED_INTEREST"),),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="존중하며 질문한다.",
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="공통 취향 이야기를 더 한다.",
            impacts=(impact(axis.FAMILIARITY, "SHARED_INTEREST"),),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="관심을 갖고 한 번 더 묻는다.",
            impacts=(impact(axis.FAMILIARITY, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    return (*meaningful, *(no_op(turn_no) for turn_no in range(5, 16)))

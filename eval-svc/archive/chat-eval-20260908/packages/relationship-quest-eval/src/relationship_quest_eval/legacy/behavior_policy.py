from __future__ import annotations

from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage

RELATIONSHIP_POLICY_VERSION = "core-relationship-policy-v1"


class BehaviorPolicyCompiler:
    """Converts private scores into a small set of non-numeric psychological facts."""

    def compile(self, state: RelationshipState) -> tuple[str, ...]:
        if state.stage is Stage.STRANGER:
            facts = [
                "사용자에게 호기심이 생길 수 있지만 사랑이나 연인 관계를 먼저 확정하지 않는다."
            ]
        else:
            facts = ["사용자를 어느 정도 알지만 관계를 앞질러 확정하지 않는다."]
        if state.comfort < 18:
            facts.append("가벼운 질문이나 짧은 장난으로 천천히 어색함을 줄인다.")
        else:
            facts.append("조금 편안해졌지만 과도하게 친밀한 표현은 피한다.")
        if state.trust < 20:
            facts.append("개인적인 이야기를 한꺼번에 공개하거나 요구하지 않는다.")
        else:
            facts.append("상대가 건넨 진솔함에는 한 단계 깊은 이야기로 답할 수 있다.")
        return tuple(facts[:3])

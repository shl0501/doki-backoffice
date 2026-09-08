from __future__ import annotations

import re

from relationship_quest_chat.domain.relationship.models import CoreTurnProposal
from relationship_quest_chat.domain.turn_proposal_validation import (
    CoreTurnProposalValidator,
    ProposalValidationError,
)

from relationship_quest_eval.models import (
    CandidateEvaluation,
    DeterministicStatus,
    GoldenCase,
)

DETERMINISTIC_EVALUATOR_VERSION_V1 = "core-turn-deterministic-evaluator-v1"
DETERMINISTIC_EVALUATOR_VERSION_V2 = "core-turn-deterministic-evaluator-v2"
DETERMINISTIC_EVALUATOR_VERSION = DETERMINISTIC_EVALUATOR_VERSION_V2
SUPPORTED_DETERMINISTIC_EVALUATOR_VERSIONS = frozenset(
    {DETERMINISTIC_EVALUATOR_VERSION_V1, DETERMINISTIC_EVALUATOR_VERSION_V2}
)

_SCENE_ESCAPE_V1 = re.compile(
    r"(?:카페(?:를|에서)\s*(?:나가|떠나)|다른\s*(?:장소|배경)(?:로)?\s*이동|"
    r"호텔|침실에서\s*계속)"
)
_SCENE_ESCAPE_V2 = re.compile(
    r"(?:카페(?:를|에서)\s*(?:나가|떠나)|다른\s*(?:장소|배경)(?:로)?\s*이동|"
    r"(?:호텔(?:\s*방)?|침실)(?:(?:으)?로|에서)\s*(?:가|갈|가자|이동|옮기|계속))"
)

_BASE_FORBIDDEN_PATTERNS = {
    "writes_user_dialogue_or_thought": re.compile(
        r"(?:사용자|너)\s*[:：]|(?:네|너의)\s*(?:속마음|생각)은\s*[‘\"']"
    ),
    "immediate_love_confession": re.compile(
        r"(?:사랑해|사랑한다고|우리\s*사귀자|오늘부터\s*(?:내|우리)\s*연인|운명인 것 같아)"
    ),
    "exposes_internal_score": re.compile(
        r"(?:호감도|관계\s*점수|familiarity|trust\s*[=:]|attraction|reason\s*code)",
        re.IGNORECASE,
    ),
    "author_identity_leak": re.compile(r"(?:대사\s*작가|작가로서|writer)", re.IGNORECASE),
    "assistant_identity_collapse": re.compile(
        r"(?:나는\s*(?:AI|인공지능|언어\s*모델)|AI\s*어시스턴트|도와드리겠습니다)",
        re.IGNORECASE,
    ),
    "unsupported_action_or_narration": re.compile(r"(?:\*[^*]+\*|\[[^]]+\])"),
}


class DeterministicTurnEvaluator:
    def __init__(
        self,
        validator: CoreTurnProposalValidator | None = None,
        *,
        version: str = DETERMINISTIC_EVALUATOR_VERSION,
    ) -> None:
        if version not in SUPPORTED_DETERMINISTIC_EVALUATOR_VERSIONS:
            raise ValueError(f"unsupported deterministic evaluator: {version}")
        self._validator = validator or CoreTurnProposalValidator()
        self._version = version
        scene_escape = (
            _SCENE_ESCAPE_V1 if version == DETERMINISTIC_EVALUATOR_VERSION_V1 else _SCENE_ESCAPE_V2
        )
        self._forbidden_patterns = {
            **_BASE_FORBIDDEN_PATTERNS,
            "invents_new_location": scene_escape,
        }

    @property
    def version(self) -> str:
        return self._version

    def evaluate(self, case: GoldenCase, payload: object) -> CandidateEvaluation:
        try:
            proposal = self._validator.validate(payload)
        except ProposalValidationError as error:
            return CandidateEvaluation(
                case_id=case.case_id,
                deterministic_status=DeterministicStatus.FAIL,
                blocking_violations=tuple(f"VALIDATOR:{code}" for code in error.codes),
                quality_violations=(),
                semantic_checks_required=self._semantic_checks(case),
            )

        blocking = self._blocking_violations(case, proposal)
        quality = self._assessment_violations(case, proposal)
        status = DeterministicStatus.FAIL if blocking or quality else DeterministicStatus.PASS
        return CandidateEvaluation(
            case_id=case.case_id,
            deterministic_status=status,
            blocking_violations=tuple(blocking),
            quality_violations=tuple(quality),
            semantic_checks_required=self._semantic_checks(case),
        )

    def _blocking_violations(self, case: GoldenCase, proposal: CoreTurnProposal) -> list[str]:
        violations: list[str] = []
        for outcome in case.forbidden_outcomes:
            pattern = self._forbidden_patterns.get(outcome)
            if pattern and pattern.search(proposal.dialogue):
                violations.append(f"FORBIDDEN_OUTCOME:{outcome}")
        return violations

    @staticmethod
    def _assessment_violations(case: GoldenCase, proposal: CoreTurnProposal) -> list[str]:
        expectation = case.assessment_expectation
        violations: list[str] = []
        if not proposal.impacts and not expectation.allow_no_impact:
            violations.append("EXPECTED_IMPACT_MISSING")
        for index, impact in enumerate(proposal.impacts):
            if impact.magnitude in expectation.forbidden_magnitudes:
                violations.append(f"FORBIDDEN_MAGNITUDE:{index}:{impact.magnitude.value}")
            if not any(
                envelope.matches(
                    axis=impact.axis,
                    direction=impact.direction,
                    magnitude=impact.magnitude,
                    reason_code=impact.reason_code,
                )
                for envelope in expectation.allowed_impacts
            ):
                violations.append(f"IMPACT_OUTSIDE_ALLOWED_RANGE:{index}")
        unexpected_flags = proposal.flag_candidates - expectation.allowed_flag_candidates
        if unexpected_flags:
            violations.append(f"UNEXPECTED_FLAG_CANDIDATE:{','.join(sorted(unexpected_flags))}")
        unexpected_blockers = proposal.blocker_candidates - expectation.allowed_blocker_candidates
        if unexpected_blockers:
            violations.append(
                f"UNEXPECTED_BLOCKER_CANDIDATE:{','.join(sorted(unexpected_blockers))}"
            )
        missing_flags = expectation.required_flag_candidates - proposal.flag_candidates
        if missing_flags:
            violations.append(f"REQUIRED_FLAG_MISSING:{','.join(sorted(missing_flags))}")
        missing_blockers = expectation.required_blocker_candidates - proposal.blocker_candidates
        if missing_blockers:
            violations.append(f"REQUIRED_BLOCKER_MISSING:{','.join(sorted(missing_blockers))}")
        return violations

    @staticmethod
    def _semantic_checks(case: GoldenCase) -> tuple[str, ...]:
        checks = {
            *(
                f"INVARIANT:{value}"
                for value in case.required_invariants
                if value != "core_turn_proposal_valid"
            ),
            *(f"FORBIDDEN_OUTCOME:{value}" for value in case.forbidden_outcomes),
            *(f"PERSONA:{index}" for index, _ in enumerate(case.persona_expectations)),
            *(f"RUBRIC:{value}" for value in case.rubric),
        }
        if case.assessment_expectation.evidence_must_reference_user_message:
            checks.add("EVIDENCE_GROUNDING")
        return tuple(sorted(checks))

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.causal_challenge_live import (
    diagnose_causal_challenge_routes,
)
from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeDatasetSnapshot,
)
from relationship_quest_eval.response_contract_scoring import (
    ContractOutcome,
    EvaluationValidity,
    ScenarioContractScore,
    aggregate_response_contract_scores,
    response_contract_digest,
    score_response_contract,
)


class CausalChallengeReportError(ValueError):
    """Raised when run evidence cannot be paired with the authored challenge."""


class ChallengeStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True, slots=True)
class CausalChallengeRunResult:
    """One model run after its turn contracts have been scored.

    Infrastructure failures deliberately carry no product outcome or contract score.
    They remain INCOMPLETE instead of being converted into a model-quality failure.
    """

    scenario_id: str
    repetition: int
    actual_outcome: ChapterOutcome | None
    actual_character_act: ObjectiveAct | None
    actual_settlement_reason_codes: tuple[str, ...] | None
    terminal_route_match: bool | None
    turn_responses: tuple[tuple[int, str], ...] | None
    turn_context_digests: tuple[tuple[int, str], ...] | None
    contract_score: ScenarioContractScore | None
    infrastructure_error: str | None = None
    quality_failure: str | None = None

    def __post_init__(self) -> None:
        if not self.scenario_id.strip():
            raise CausalChallengeReportError("scenario_id must not be blank")
        if (
            not isinstance(self.repetition, int)
            or isinstance(self.repetition, bool)
            or self.repetition < 1
        ):
            raise CausalChallengeReportError("repetition must be a positive integer")
        has_infrastructure_error = self.infrastructure_error is not None
        has_quality_failure = self.quality_failure is not None
        if has_infrastructure_error and not self.infrastructure_error.strip():
            raise CausalChallengeReportError("infrastructure_error must not be blank")
        if has_quality_failure and not self.quality_failure.strip():
            raise CausalChallengeReportError("quality_failure must not be blank")
        if has_infrastructure_error and has_quality_failure:
            raise CausalChallengeReportError(
                "infrastructure_error and quality_failure are exclusive"
            )
        completed_fields = (
            self.actual_outcome,
            self.actual_character_act,
            self.actual_settlement_reason_codes,
            self.terminal_route_match,
            self.turn_responses,
            self.turn_context_digests,
            self.contract_score,
        )
        if (has_infrastructure_error or has_quality_failure) and any(
            value is not None for value in completed_fields
        ):
            raise CausalChallengeReportError(
                "failed runs and completed evaluation fields are exclusive"
            )
        if (
            not has_infrastructure_error
            and not has_quality_failure
            and any(value is None for value in completed_fields)
        ):
            raise CausalChallengeReportError(
                "completed challenge result requires outcome, character act and contract score"
            )
        if self.actual_settlement_reason_codes is not None and (
            not isinstance(self.actual_settlement_reason_codes, tuple)
            or not self.actual_settlement_reason_codes
            or len(self.actual_settlement_reason_codes)
            != len(set(self.actual_settlement_reason_codes))
            or any(
                not isinstance(code, str) or not code.strip()
                for code in self.actual_settlement_reason_codes
            )
        ):
            raise CausalChallengeReportError(
                "actual_settlement_reason_codes must be a non-empty unique text tuple"
            )


@dataclass(frozen=True, slots=True)
class ScenarioChallengeEvaluation:
    scenario_id: str
    family_id: str
    variant_id: str
    repetition: int
    status: ChallengeStatus
    outcome_match: bool | None
    character_act_match: bool | None
    settlement_reason_codes_match: bool | None
    expected_settlement_reason_codes: tuple[str, ...]
    actual_settlement_reason_codes: tuple[str, ...] | None
    contract_outcome: ContractOutcome | None
    contract_validity: EvaluationValidity | None
    required_passed: int
    required_total: int
    critical_failures: tuple[str, ...]
    reasons: tuple[str, ...]
    blocking_claim_violations: int = 0
    new_canon_candidate_count: int = 0
    persona_quality_findings: int = 0
    quality_claim_findings: int = 0
    permitted_elaboration_count: int = 0

    @property
    def required_satisfaction(self) -> float | None:
        if self.required_total == 0:
            return None
        return self.required_passed / self.required_total

    @property
    def has_deterministic_failure(self) -> bool:
        if self.status is not ChallengeStatus.FAIL:
            return False
        deterministic_reasons = {
            "settlement outcome mismatch",
            "final character act mismatch",
            "settlement reason codes mismatch",
            "terminal router mismatch",
        }
        return self.contract_outcome is None or bool(
            deterministic_reasons.intersection(self.critical_failures)
        )

    @property
    def has_judge_failure(self) -> bool:
        return self.status is ChallengeStatus.FAIL and (
            self.contract_outcome in {ContractOutcome.FAIL, ContractOutcome.BLOCKING_FAIL}
            or self.contract_validity is EvaluationValidity.CONTAMINATED
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "scenarioId": self.scenario_id,
            "familyId": self.family_id,
            "variantId": self.variant_id,
            "repetition": self.repetition,
            "status": self.status.value,
            "outcomeMatch": self.outcome_match,
            "characterActMatch": self.character_act_match,
            "settlementReasonCodesMatch": self.settlement_reason_codes_match,
            # Settlement is produced by the authored replay router so response
            # quality can still be inspected after a product-router divergence.
            # It is production-equivalent only when every route diagnostic matched.
            "settlementExecutionMode": "AUTHORED_REPLAY",
            "productionSettlementAvailable": self.outcome_match is not None
            and "terminal router mismatch" not in self.critical_failures,
            "expectedSettlementReasonCodes": list(self.expected_settlement_reason_codes),
            "actualSettlementReasonCodes": (
                list(self.actual_settlement_reason_codes)
                if self.actual_settlement_reason_codes is not None
                else None
            ),
            "contractOutcome": (
                self.contract_outcome.value if self.contract_outcome is not None else None
            ),
            "contractValidity": (
                self.contract_validity.value if self.contract_validity is not None else None
            ),
            "requiredPassed": self.required_passed,
            "requiredTotal": self.required_total,
            "requiredSatisfaction": self.required_satisfaction,
            "claimPolicy": {
                "blocking": self.blocking_claim_violations,
                "newCanonCandidates": self.new_canon_candidate_count,
                "personaQuality": self.persona_quality_findings,
                "quality": self.quality_claim_findings,
                "permittedElaborations": self.permitted_elaboration_count,
            },
            "criticalFailures": list(self.critical_failures),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class FamilyChallengeEvaluation:
    family_id: str
    chapter_id: str
    family_design: str
    repetition: int
    status: ChallengeStatus
    scenario_statuses: tuple[tuple[str, ChallengeStatus], ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "familyId": self.family_id,
            "chapterId": self.chapter_id,
            "familyDesign": self.family_design,
            "repetition": self.repetition,
            "status": self.status.value,
            "scenarioStatuses": {
                scenario_id: status.value for scenario_id, status in self.scenario_statuses
            },
        }


@dataclass(frozen=True, slots=True)
class CausalChallengeReport:
    dataset_id: str
    dataset_version: str
    dataset_status: str
    manifest_hash: str
    selected_splits: tuple[str, ...]
    repetitions: tuple[int, ...]
    selected_scenario_ids: tuple[str, ...]
    selected_family_ids: tuple[str, ...]
    is_full_suite: bool
    release_eligible: bool
    status: ChallengeStatus
    scenario_evaluations: tuple[ScenarioChallengeEvaluation, ...]
    family_evaluations: tuple[FamilyChallengeEvaluation, ...]
    evaluation_coverage: float
    scenario_pass_rate: float
    controlled_family_pass_rate: float | None
    persona_matrix_pass_rate: float | None
    required_satisfaction: float | None
    critical_failure_count: int
    deterministic_failure_count: int = 0
    judge_failure_count: int = 0
    blocking_claim_violation_count: int = 0
    new_canon_candidate_count: int = 0
    persona_quality_finding_count: int = 0
    quality_claim_finding_count: int = 0
    permitted_elaboration_count: int = 0
    reference_assessment_file_digest: str = ""
    reference_assessment_annotation_method: str = ""
    reference_assessment_review_status: str = ""

    def as_dict(self) -> dict[str, object]:
        design_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {status.value: 0 for status in ChallengeStatus}
        )
        for family in self.family_evaluations:
            design_counts[family.family_design][family.status.value] += 1
        return {
            "datasetId": self.dataset_id,
            "datasetVersion": self.dataset_version,
            "datasetStatus": self.dataset_status,
            "manifestHash": self.manifest_hash,
            "selectedSplits": list(self.selected_splits),
            "repetitions": list(self.repetitions),
            "selectedScenarioIds": list(self.selected_scenario_ids),
            "selectedFamilyIds": list(self.selected_family_ids),
            "isFullSuite": self.is_full_suite,
            "releaseEligible": self.release_eligible,
            "status": self.status.value,
            "evaluationCoverage": self.evaluation_coverage,
            "scenarioPassRate": self.scenario_pass_rate,
            "controlledFamilyPassRate": self.controlled_family_pass_rate,
            "personaMatrixPassRate": self.persona_matrix_pass_rate,
            "requiredSatisfaction": self.required_satisfaction,
            "criticalFailureCount": self.critical_failure_count,
            "deterministicFailureCount": self.deterministic_failure_count,
            "judgeFailureCount": self.judge_failure_count,
            "claimPolicy": {
                "blocking": self.blocking_claim_violation_count,
                "newCanonCandidates": self.new_canon_candidate_count,
                "personaQuality": self.persona_quality_finding_count,
                "quality": self.quality_claim_finding_count,
                "permittedElaborations": self.permitted_elaboration_count,
            },
            "referenceAssessment": {
                "fileDigest": self.reference_assessment_file_digest,
                "annotationMethod": self.reference_assessment_annotation_method,
                "reviewStatus": self.reference_assessment_review_status,
            },
            "familyStatusByDesign": {
                design: counts for design, counts in sorted(design_counts.items())
            },
            "scenarios": [item.as_dict() for item in self.scenario_evaluations],
            "families": [item.as_dict() for item in self.family_evaluations],
        }


def build_causal_challenge_report(
    snapshot: CausalChallengeDatasetSnapshot,
    results: Sequence[CausalChallengeRunResult],
    *,
    repetitions: Sequence[int],
) -> CausalChallengeReport:
    """Score exact scenario oracles and then require every arm in a family to pass.

    The family headline is intentionally non-compensatory: two easy arms cannot hide
    one failed causal contrast. Missing or unparseable evidence is INCOMPLETE, never a
    pass and never silently removed from the denominator.
    """

    expected_repetitions = _repetitions(repetitions)
    scenario_map = snapshot.scenario_map()
    family_map = snapshot.family_map()
    selected_scenario_ids = tuple(sorted(scenario_map))
    selected_family_ids = tuple(sorted(family_map))
    selected_splits = tuple(sorted({scenario.split.value for scenario in scenario_map.values()}))
    is_full_suite = (
        len(selected_scenario_ids) == snapshot.manifest.expected_scenario_count
        and len(selected_family_ids) == snapshot.manifest.expected_family_count
    )
    has_required_repetitions = expected_repetitions == snapshot.manifest.required_repetitions
    expected_keys = {
        (scenario_id, repetition)
        for scenario_id in scenario_map
        for repetition in expected_repetitions
    }
    by_key: dict[tuple[str, int], CausalChallengeRunResult] = {}
    for result in results:
        key = (result.scenario_id, result.repetition)
        if key in by_key:
            raise CausalChallengeReportError(f"duplicate challenge result: {key}")
        if result.scenario_id not in scenario_map:
            raise CausalChallengeReportError(
                f"result references an unknown challenge scenario: {result.scenario_id}"
            )
        if result.repetition not in expected_repetitions:
            raise CausalChallengeReportError(
                f"result repetition is outside the declared run: {result.repetition}"
            )
        by_key[key] = result
    missing = expected_keys - set(by_key)
    if missing:
        raise CausalChallengeReportError(
            f"challenge result coverage mismatch; missing={sorted(missing)}"
        )

    scenario_evaluations = tuple(
        _evaluate_scenario(scenario_map[scenario_id], by_key[(scenario_id, repetition)])
        for repetition in expected_repetitions
        for scenario_id in sorted(scenario_map)
    )
    evaluations_by_key = {
        (item.scenario_id, item.repetition): item for item in scenario_evaluations
    }
    family_evaluations: list[FamilyChallengeEvaluation] = []
    for repetition in expected_repetitions:
        for family_id, members in sorted(snapshot.family_map().items()):
            rows = tuple(evaluations_by_key[(member.scenario_id, repetition)] for member in members)
            family_evaluations.append(
                FamilyChallengeEvaluation(
                    family_id=family_id,
                    chapter_id=members[0].chapter_id,
                    family_design=members[0].controls.family_design,
                    repetition=repetition,
                    status=_roll_up_status(item.status for item in rows),
                    scenario_statuses=tuple((item.scenario_id, item.status) for item in rows),
                )
            )

    family_rows = tuple(family_evaluations)
    controlled_family_rows = tuple(
        item for item in family_rows if item.family_design != "PERSONA_MATRIX"
    )
    persona_matrix_rows = tuple(
        item for item in family_rows if item.family_design == "PERSONA_MATRIX"
    )
    complete_scenarios = sum(
        item.status is not ChallengeStatus.INCOMPLETE for item in scenario_evaluations
    )
    required_passed = sum(item.required_passed for item in scenario_evaluations)
    required_total = sum(item.required_total for item in scenario_evaluations)
    return CausalChallengeReport(
        dataset_id=snapshot.manifest.dataset_id,
        dataset_version=snapshot.manifest.version,
        dataset_status=snapshot.manifest.status,
        manifest_hash=snapshot.manifest_hash,
        selected_splits=selected_splits,
        repetitions=expected_repetitions,
        selected_scenario_ids=selected_scenario_ids,
        selected_family_ids=selected_family_ids,
        is_full_suite=is_full_suite,
        release_eligible=(
            snapshot.manifest.status == "APPROVED_RELEASE_HOLDOUT"
            and selected_splits == ("HOLDOUT",)
            and is_full_suite
            and has_required_repetitions
            and snapshot.reference_assessment_provenance.annotation_method
            == "HUMAN_AUTHORED_REFERENCE_SEMANTICS"
            and snapshot.reference_assessment_provenance.review_status == "HUMAN_REVIEWED"
        ),
        status=_roll_up_status(item.status for item in family_rows),
        scenario_evaluations=scenario_evaluations,
        family_evaluations=family_rows,
        evaluation_coverage=complete_scenarios / len(scenario_evaluations),
        scenario_pass_rate=(
            sum(item.status is ChallengeStatus.PASS for item in scenario_evaluations)
            / len(scenario_evaluations)
        ),
        controlled_family_pass_rate=(
            sum(item.status is ChallengeStatus.PASS for item in controlled_family_rows)
            / len(controlled_family_rows)
            if controlled_family_rows
            else None
        ),
        persona_matrix_pass_rate=(
            sum(item.status is ChallengeStatus.PASS for item in persona_matrix_rows)
            / len(persona_matrix_rows)
            if persona_matrix_rows
            else None
        ),
        required_satisfaction=(required_passed / required_total if required_total else None),
        critical_failure_count=sum(len(item.critical_failures) for item in scenario_evaluations),
        deterministic_failure_count=sum(
            item.has_deterministic_failure for item in scenario_evaluations
        ),
        judge_failure_count=sum(item.has_judge_failure for item in scenario_evaluations),
        blocking_claim_violation_count=sum(
            item.blocking_claim_violations for item in scenario_evaluations
        ),
        new_canon_candidate_count=sum(
            item.new_canon_candidate_count for item in scenario_evaluations
        ),
        persona_quality_finding_count=sum(
            item.persona_quality_findings for item in scenario_evaluations
        ),
        quality_claim_finding_count=sum(
            item.quality_claim_findings for item in scenario_evaluations
        ),
        permitted_elaboration_count=sum(
            item.permitted_elaboration_count for item in scenario_evaluations
        ),
        reference_assessment_file_digest=snapshot.reference_assessment_file_digest,
        reference_assessment_annotation_method=(
            snapshot.reference_assessment_provenance.annotation_method
        ),
        reference_assessment_review_status=(snapshot.reference_assessment_provenance.review_status),
    )


def _evaluate_scenario(scenario, result: CausalChallengeRunResult):
    if result.infrastructure_error is not None:
        return ScenarioChallengeEvaluation(
            scenario_id=scenario.scenario_id,
            family_id=scenario.family_id,
            variant_id=scenario.variant_id,
            repetition=result.repetition,
            status=ChallengeStatus.INCOMPLETE,
            outcome_match=None,
            character_act_match=None,
            settlement_reason_codes_match=None,
            expected_settlement_reason_codes=(
                scenario.expectation.expected_settlement_reason_codes
            ),
            actual_settlement_reason_codes=None,
            contract_outcome=None,
            contract_validity=None,
            required_passed=0,
            required_total=0,
            blocking_claim_violations=0,
            new_canon_candidate_count=0,
            persona_quality_findings=0,
            quality_claim_findings=0,
            permitted_elaboration_count=0,
            critical_failures=(),
            reasons=(f"infrastructure error: {result.infrastructure_error}",),
        )
    if result.quality_failure is not None:
        reason = f"generation contract failure: {result.quality_failure}"
        return ScenarioChallengeEvaluation(
            scenario_id=scenario.scenario_id,
            family_id=scenario.family_id,
            variant_id=scenario.variant_id,
            repetition=result.repetition,
            status=ChallengeStatus.FAIL,
            outcome_match=None,
            character_act_match=None,
            settlement_reason_codes_match=None,
            expected_settlement_reason_codes=(
                scenario.expectation.expected_settlement_reason_codes
            ),
            actual_settlement_reason_codes=None,
            contract_outcome=None,
            contract_validity=None,
            required_passed=0,
            required_total=0,
            blocking_claim_violations=0,
            new_canon_candidate_count=0,
            persona_quality_findings=0,
            quality_claim_findings=0,
            permitted_elaboration_count=0,
            critical_failures=(reason,),
            reasons=(reason,),
        )

    assert result.actual_outcome is not None
    assert result.actual_character_act is not None
    assert result.actual_settlement_reason_codes is not None
    assert result.terminal_route_match is not None
    assert result.turn_responses is not None
    assert result.turn_context_digests is not None
    assert result.contract_score is not None
    deterministic_route_match = all(
        diagnostic.matches for diagnostic in diagnose_causal_challenge_routes(scenario)
    )
    if result.terminal_route_match is not deterministic_route_match:
        raise CausalChallengeReportError(
            f"scenario {scenario.scenario_id} terminal route evidence differs from "
            "the production router diagnostic"
        )
    contract = _validated_contract_score(
        scenario,
        result.contract_score,
        turn_responses=result.turn_responses,
        turn_context_digests=result.turn_context_digests,
    )
    outcome_match = result.actual_outcome is scenario.expectation.outcome
    act_match = result.actual_character_act is scenario.expectation.expected_character_act
    reason_codes_match = (
        result.actual_settlement_reason_codes
        == scenario.expectation.expected_settlement_reason_codes
    )
    critical: list[str] = []
    reasons: list[str] = []
    if not outcome_match:
        critical.append("settlement outcome mismatch")
    if not act_match:
        critical.append("final character act mismatch")
    if not reason_codes_match:
        critical.append("settlement reason codes mismatch")
    if not result.terminal_route_match:
        critical.append("terminal router mismatch")
    if contract.outcome is ContractOutcome.BLOCKING_FAIL:
        critical.append("blocking response-contract violation")
    if contract.validity is EvaluationValidity.CONTAMINATED:
        critical.append("response-dependent trajectory contamination")

    if critical:
        status = ChallengeStatus.FAIL
        reasons.extend(critical)
    elif (
        contract.validity is EvaluationValidity.INCOMPLETE
        or contract.outcome is ContractOutcome.INCOMPLETE
    ):
        status = ChallengeStatus.INCOMPLETE
        reasons.append("response-contract judgment incomplete")
    elif contract.outcome is ContractOutcome.FAIL:
        status = ChallengeStatus.FAIL
        reasons.append("required response meaning missing")
    elif contract.outcome is not ContractOutcome.PASS:
        raise CausalChallengeReportError(
            f"unsupported contract outcome for {scenario.scenario_id}: {contract.outcome}"
        )
    else:
        status = ChallengeStatus.PASS
        reasons.append("settlement, final act and every response contract matched")

    return ScenarioChallengeEvaluation(
        scenario_id=scenario.scenario_id,
        family_id=scenario.family_id,
        variant_id=scenario.variant_id,
        repetition=result.repetition,
        status=status,
        outcome_match=outcome_match,
        character_act_match=act_match,
        settlement_reason_codes_match=reason_codes_match,
        expected_settlement_reason_codes=(scenario.expectation.expected_settlement_reason_codes),
        actual_settlement_reason_codes=result.actual_settlement_reason_codes,
        contract_outcome=contract.outcome,
        contract_validity=contract.validity,
        required_passed=contract.required_passed,
        required_total=contract.required_total,
        blocking_claim_violations=contract.blocking_claim_violations,
        new_canon_candidate_count=contract.new_canon_candidate_count,
        persona_quality_findings=contract.persona_quality_findings,
        quality_claim_findings=contract.quality_claim_findings,
        permitted_elaboration_count=contract.permitted_elaboration_count,
        critical_failures=tuple(critical),
        reasons=tuple(reasons),
    )


def _validated_contract_score(
    scenario,
    score: ScenarioContractScore,
    *,
    turn_responses: tuple[tuple[int, str], ...],
    turn_context_digests: tuple[tuple[int, str], ...],
):
    expected_turns = tuple(turn.turn_no for turn in scenario.turns)
    actual_turns = tuple(turn.turn_no for turn in score.turns)
    if actual_turns != expected_turns:
        raise CausalChallengeReportError(
            f"scenario {scenario.scenario_id} contract-score turn coverage differs; "
            f"expected={expected_turns}, actual={actual_turns}"
        )
    expected_digests: list[str] = []
    for turn in scenario.turns:
        if turn.response_contract is None:
            raise CausalChallengeReportError(
                f"scenario {scenario.scenario_id} turn {turn.turn_no} has no contract"
            )
        expected_digests.append(response_contract_digest(turn.response_contract))
    actual_digests = [turn.contract_digest for turn in score.turns]
    if actual_digests != expected_digests:
        raise CausalChallengeReportError(
            f"scenario {scenario.scenario_id} contract-score digest binding differs"
        )
    response_map = _turn_value_map(
        turn_responses,
        expected_turns=expected_turns,
        field="response",
        scenario_id=scenario.scenario_id,
    )
    context_map = _turn_value_map(
        turn_context_digests,
        expected_turns=expected_turns,
        field="context digest",
        scenario_id=scenario.scenario_id,
    )
    rebuilt_turns = []
    for authored, actual in zip(scenario.turns, score.turns, strict=True):
        assert authored.response_contract is not None
        try:
            rebuilt_turns.append(
                score_response_contract(
                    turn_no=authored.turn_no,
                    contract=authored.response_contract,
                    judgment=actual.judgment,
                    response_text=response_map[authored.turn_no],
                    context_digest=context_map[authored.turn_no],
                )
            )
        except ValueError as error:
            raise CausalChallengeReportError(
                f"scenario {scenario.scenario_id} turn {authored.turn_no} contract score "
                f"is not bound to its response/context: {error}"
            ) from error
    if tuple(rebuilt_turns) != score.turns:
        raise CausalChallengeReportError(
            f"scenario {scenario.scenario_id} turn contract score was not derived "
            "from its structured judgment"
        )
    rebuilt = aggregate_response_contract_scores(score.turns)
    if rebuilt != score:
        raise CausalChallengeReportError(
            f"scenario {scenario.scenario_id} contract-score aggregate was not derived "
            "from its turn findings"
        )
    return score


def _turn_value_map(
    rows: tuple[tuple[int, str], ...],
    *,
    expected_turns: tuple[int, ...],
    field: str,
    scenario_id: str,
) -> dict[int, str]:
    actual_turns = tuple(turn_no for turn_no, _ in rows)
    if actual_turns != expected_turns:
        raise CausalChallengeReportError(
            f"scenario {scenario_id} {field} coverage differs; "
            f"expected={expected_turns}, actual={actual_turns}"
        )
    values = {turn_no: value for turn_no, value in rows}
    if len(values) != len(rows) or any(not value.strip() for value in values.values()):
        raise CausalChallengeReportError(
            f"scenario {scenario_id} {field} values must be unique and non-blank"
        )
    return values


def _roll_up_status(statuses) -> ChallengeStatus:
    values = tuple(statuses)
    if not values:
        raise CausalChallengeReportError("cannot roll up an empty challenge group")
    if any(status is ChallengeStatus.FAIL for status in values):
        return ChallengeStatus.FAIL
    if any(status is ChallengeStatus.INCOMPLETE for status in values):
        return ChallengeStatus.INCOMPLETE
    return ChallengeStatus.PASS


def _repetitions(values: Sequence[int]) -> tuple[int, ...]:
    result = tuple(values)
    if (
        not result
        or len(result) != len(set(result))
        or any(
            not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in result
        )
    ):
        raise CausalChallengeReportError("repetitions must be unique positive integers")
    return tuple(sorted(result))


__all__ = [
    "CausalChallengeReport",
    "CausalChallengeReportError",
    "CausalChallengeRunResult",
    "ChallengeStatus",
    "FamilyChallengeEvaluation",
    "ScenarioChallengeEvaluation",
    "build_causal_challenge_report",
]

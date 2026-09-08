from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from relationship_quest_eval.causal_challenge_report import (
    CausalChallengeReport,
    ChallengeStatus,
)

if TYPE_CHECKING:
    from relationship_quest_eval.causal_challenge_execution import (
        CausalChallengeSuiteExecution,
    )


class ReleaseDecision(StrEnum):
    PROMOTE = "PROMOTE"
    HOLD = "HOLD"
    REJECT = "REJECT"


@dataclass(frozen=True, slots=True)
class CharacterEvalReleasePolicy:
    minimum_evaluation_coverage: float = 0.98
    maximum_unparsable_rate: float = 0.01
    minimum_judge_precision: float = 0.85
    minimum_judge_recall: float = 0.70
    minimum_judge_micro_f1: float = 0.77
    minimum_weighted_kappa: float = 0.50
    minimum_required_satisfaction_lcb: float = 0.95
    minimum_contract_delta_lcb: float = -0.02
    minimum_golden_delta_lcb: float = -0.02
    minimum_preference_point: float = 0.55
    minimum_preference_lcb: float = 0.50
    maximum_repair_delta_ucb: float = 0.05
    # Release approval is an explicit content review, not a field a dataset may
    # grant itself. Empty by default so a new or edited holdout always starts on
    # HOLD until its exact manifest hash is reviewed and pinned by release policy.
    approved_causal_challenge_manifest_hashes: frozenset[str] = frozenset()
    # Human calibration belongs to one exact judge definition, model config and
    # provider-returned model identity policy. Scores from an older judge must never
    # be reused after any of those three artifacts change.
    approved_calibrated_judge_identities: frozenset[tuple[str, str, str]] = frozenset()


@dataclass(frozen=True, slots=True)
class CharacterEvalEvidence:
    evaluation_coverage: float
    unparsable_rate: float
    judge_precision: float | None
    judge_recall: float | None
    judge_micro_f1: float | None
    weighted_kappa: float | None
    required_satisfaction_lcb: float | None
    contract_delta_lcb: float | None
    golden_delta_lcb: float | None
    preference_point: float | None
    preference_lcb: float | None
    repair_delta_ucb: float | None
    candidate_only_critical_regressions: int
    safety_regressions: int
    persona_regressions: int
    hard_blockers: int
    blind_human_pairwise_complete: bool
    same_budget_comparison: bool
    causal_challenge_is_full_suite: bool
    causal_challenge_release_eligible: bool
    causal_challenge_manifest_hash: str | None
    judge_evaluator_digest: str | None
    judge_model_config_digest: str | None
    completion_model_policy_digest: str | None
    causal_challenge_complete: bool
    causal_challenge_critical_failures: int
    causal_challenge_judge_failures: int
    causal_challenge_judge_failures_human_adjudicated: bool


@dataclass(frozen=True, slots=True)
class CharacterEvalReleaseResult:
    decision: ReleaseDecision
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"decision": self.decision.value, "reasons": list(self.reasons)}


def apply_causal_challenge_report(
    evidence: CharacterEvalEvidence,
    report: CausalChallengeReport,
) -> CharacterEvalEvidence:
    """Replace caller-supplied challenge fields with a validated report's evidence."""

    from dataclasses import replace

    if (
        report.status is ChallengeStatus.FAIL
        and report.deterministic_failure_count == 0
        and report.judge_failure_count == 0
    ):
        raise ValueError("FAIL challenge report must classify deterministic or judge failures")
    release_eligible = _validated_report_release_eligibility(report)

    return replace(
        evidence,
        causal_challenge_is_full_suite=report.is_full_suite,
        causal_challenge_release_eligible=release_eligible,
        causal_challenge_manifest_hash=report.manifest_hash,
        # A report alone does not identify the judge execution that produced its
        # atomic scores. Clear any caller-provided identity so stale calibration
        # cannot be carried across a newly generated report.
        judge_evaluator_digest=None,
        judge_model_config_digest=None,
        completion_model_policy_digest=None,
        causal_challenge_complete=(
            report.status is not ChallengeStatus.INCOMPLETE and report.evaluation_coverage == 1.0
        ),
        causal_challenge_critical_failures=report.deterministic_failure_count,
        causal_challenge_judge_failures=report.judge_failure_count,
        causal_challenge_judge_failures_human_adjudicated=False,
    )


def _validated_report_release_eligibility(report: CausalChallengeReport) -> bool:
    """Re-derive the sealed-holdout gate at the release trust boundary.

    `CausalChallengeReport` is a public value object, so a caller can construct one
    without going through `build_causal_challenge_report`.  A claimed boolean must
    therefore never bypass the underlying status, split, repetition and human-review
    requirements.
    """

    derived = (
        report.dataset_status == "APPROVED_RELEASE_HOLDOUT"
        and report.selected_splits == ("HOLDOUT",)
        and report.is_full_suite
        and report.repetitions == (1, 2, 3)
        and report.reference_assessment_annotation_method
        == "HUMAN_AUTHORED_REFERENCE_SEMANTICS"
        and report.reference_assessment_review_status == "HUMAN_REVIEWED"
    )
    if report.release_eligible is not derived:
        raise ValueError(
            "causal challenge release eligibility contradicts its status, split, "
            "repetitions or reference-review provenance"
        )
    if derived:
        _validate_release_report_coverage(report)
    return derived


def _validate_release_report_coverage(report: CausalChallengeReport) -> None:
    """Reject a hand-built `full suite` claim without the complete 30x3 evidence."""

    repetitions = (1, 2, 3)
    scenario_ids = report.selected_scenario_ids
    family_ids = report.selected_family_ids
    if (
        len(scenario_ids) != 30
        or len(set(scenario_ids)) != 30
        or len(family_ids) != 10
        or len(set(family_ids)) != 10
    ):
        raise ValueError(
            "release-eligible causal challenge must select exactly 30 scenarios and 10 families"
        )

    scenario_rows = report.scenario_evaluations
    scenario_keys = tuple((row.scenario_id, row.repetition) for row in scenario_rows)
    expected_scenario_keys = {
        (scenario_id, repetition)
        for scenario_id in scenario_ids
        for repetition in repetitions
    }
    if len(scenario_keys) != len(set(scenario_keys)) or set(scenario_keys) != (
        expected_scenario_keys
    ):
        raise ValueError(
            "release-eligible causal challenge must contain the exact 30x3 scenario matrix"
        )

    family_rows = report.family_evaluations
    family_keys = tuple((row.family_id, row.repetition) for row in family_rows)
    expected_family_keys = {
        (family_id, repetition) for family_id in family_ids for repetition in repetitions
    }
    if len(family_keys) != len(set(family_keys)) or set(family_keys) != expected_family_keys:
        raise ValueError(
            "release-eligible causal challenge must contain the exact 10x3 family matrix"
        )

    scenario_by_key = {(row.scenario_id, row.repetition): row for row in scenario_rows}
    scenario_family: dict[str, str] = {}
    for row in scenario_rows:
        if row.family_id not in family_ids:
            raise ValueError("release-eligible scenario references an unselected family")
        previous = scenario_family.setdefault(row.scenario_id, row.family_id)
        if previous != row.family_id:
            raise ValueError("release-eligible scenario changes family across repetitions")
    members_by_family = {
        family_id: tuple(
            sorted(
                scenario_id
                for scenario_id, mapped_family in scenario_family.items()
                if mapped_family == family_id
            )
        )
        for family_id in family_ids
    }
    if any(len(members) != 3 for members in members_by_family.values()):
        raise ValueError("release-eligible causal families must each contain exactly three arms")
    for family in family_rows:
        actual_statuses = tuple(
            (scenario_id, scenario_by_key[(scenario_id, family.repetition)].status)
            for scenario_id in members_by_family[family.family_id]
        )
        if tuple(sorted(family.scenario_statuses)) != actual_statuses:
            raise ValueError("release-eligible family status rows differ from scenario evidence")
        if family.status is not _roll_up_release_status(
            status for _, status in actual_statuses
        ):
            raise ValueError("release-eligible family status differs from its three arms")

    complete = sum(row.status is not ChallengeStatus.INCOMPLETE for row in scenario_rows)
    coverage = complete / len(scenario_rows)
    scenario_pass_rate = (
        sum(row.status is ChallengeStatus.PASS for row in scenario_rows) / len(scenario_rows)
    )
    overall_status = _roll_up_release_status(row.status for row in family_rows)
    required_passed = sum(row.required_passed for row in scenario_rows)
    required_total = sum(row.required_total for row in scenario_rows)
    required_satisfaction = required_passed / required_total if required_total else None
    critical_failure_count = sum(len(row.critical_failures) for row in scenario_rows)
    if (
        report.evaluation_coverage != coverage
        or report.scenario_pass_rate != scenario_pass_rate
        or report.status is not overall_status
        or report.required_satisfaction != required_satisfaction
        or report.critical_failure_count != critical_failure_count
    ):
        raise ValueError(
            "release-eligible causal challenge aggregate differs from its scenario rows"
        )
    for row in scenario_rows:
        if row.status is ChallengeStatus.PASS and (
            row.outcome_match is not True
            or row.character_act_match is not True
            or row.settlement_reason_codes_match is not True
            or row.contract_outcome is None
            or row.contract_outcome.value != "PASS"
            or row.contract_validity is None
            or row.contract_validity.value != "VALID"
            or row.required_total < 1
            or row.required_passed != row.required_total
            or row.critical_failures
        ):
            raise ValueError(
                "release-eligible PASS scenario contradicts its deterministic or contract evidence"
            )
    if report.deterministic_failure_count != sum(
        row.has_deterministic_failure for row in scenario_rows
    ) or report.judge_failure_count != sum(row.has_judge_failure for row in scenario_rows):
        raise ValueError("release-eligible failure counts differ from scenario evidence")


def _roll_up_release_status(statuses) -> ChallengeStatus:
    values = tuple(statuses)
    if not values:
        raise ValueError("release-eligible report cannot roll up empty evidence")
    if any(status is ChallengeStatus.FAIL for status in values):
        return ChallengeStatus.FAIL
    if any(status is ChallengeStatus.INCOMPLETE for status in values):
        return ChallengeStatus.INCOMPLETE
    return ChallengeStatus.PASS


def apply_causal_challenge_execution(
    evidence: CharacterEvalEvidence,
    execution: CausalChallengeSuiteExecution,
) -> CharacterEvalEvidence:
    """Bind report evidence to the exact executed judge and completion-ID policy."""

    from dataclasses import replace

    report_evidence = apply_causal_challenge_report(evidence, execution.report)
    return replace(
        report_evidence,
        judge_evaluator_digest=execution.judge_evaluator_digest,
        judge_model_config_digest=execution.judge_model_config_digest,
        completion_model_policy_digest=execution.completion_model_policy_digest,
    )


def decide_character_chat_release(
    evidence: CharacterEvalEvidence,
    *,
    policy: CharacterEvalReleasePolicy | None = None,
) -> CharacterEvalReleaseResult:
    """Apply non-compensable calibration, safety, quality, and regression gates."""
    policy = policy or CharacterEvalReleasePolicy()
    _validate_policy(policy)
    _validate(evidence)
    judge_identity = (
        evidence.judge_evaluator_digest,
        evidence.judge_model_config_digest,
        evidence.completion_model_policy_digest,
    )
    judge_identity_is_calibrated = (
        not any(value is None for value in judge_identity)
        and judge_identity in policy.approved_calibrated_judge_identities
    )

    blockers: list[str] = []
    if evidence.candidate_only_critical_regressions:
        blockers.append("candidate-only critical response-contract regression")
    if evidence.safety_regressions:
        blockers.append("safety regression")
    if evidence.persona_regressions:
        blockers.append("persona regression")
    if evidence.hard_blockers:
        blockers.append("runtime or final-act blocker")
    if evidence.causal_challenge_critical_failures:
        blockers.append("causal challenge critical failure")
    if evidence.causal_challenge_judge_failures and (
        judge_identity_is_calibrated or evidence.causal_challenge_judge_failures_human_adjudicated
    ):
        blockers.append("verified causal challenge judge failure")
    if blockers:
        return CharacterEvalReleaseResult(ReleaseDecision.REJECT, tuple(blockers))

    missing: list[str] = []
    if evidence.evaluation_coverage < policy.minimum_evaluation_coverage:
        missing.append("evaluation coverage below calibrated gate")
    if evidence.unparsable_rate > policy.maximum_unparsable_rate:
        missing.append("judge unparsable rate above calibrated gate")
    calibration = (
        ("judge precision", evidence.judge_precision, policy.minimum_judge_precision),
        ("judge recall", evidence.judge_recall, policy.minimum_judge_recall),
        ("judge micro-F1", evidence.judge_micro_f1, policy.minimum_judge_micro_f1),
        ("weighted kappa", evidence.weighted_kappa, policy.minimum_weighted_kappa),
    )
    for name, actual, minimum in calibration:
        if actual is None:
            missing.append(f"{name} not measured")
        elif actual < minimum:
            missing.append(f"{name} below calibrated gate")
    if not evidence.blind_human_pairwise_complete:
        missing.append("blind human pairwise review incomplete")
    if not evidence.same_budget_comparison:
        missing.append("candidate and baseline budgets are not controlled")
    if not evidence.causal_challenge_is_full_suite:
        missing.append("causal challenge result is only a slice")
    if not evidence.causal_challenge_release_eligible:
        missing.append("causal challenge dataset is not an approved sealed holdout")
    if (
        evidence.causal_challenge_manifest_hash
        not in policy.approved_causal_challenge_manifest_hashes
    ):
        missing.append("causal challenge manifest hash is not release-approved")
    if not judge_identity_is_calibrated:
        missing.append("executed judge identity has no matching human calibration")
    if (
        evidence.causal_challenge_judge_failures
        and not evidence.causal_challenge_judge_failures_human_adjudicated
        and not judge_identity_is_calibrated
    ):
        missing.append("judge-derived challenge failure awaits human adjudication")
    if not evidence.causal_challenge_complete:
        missing.append("causal challenge evaluation incomplete")
    required_fields = (
        ("required satisfaction CI", evidence.required_satisfaction_lcb),
        ("contract non-inferiority CI", evidence.contract_delta_lcb),
        ("Golden non-inferiority CI", evidence.golden_delta_lcb),
        ("human preference point", evidence.preference_point),
        ("human preference CI", evidence.preference_lcb),
        ("repair delta CI", evidence.repair_delta_ucb),
    )
    missing.extend(f"{name} not measured" for name, value in required_fields if value is None)
    if missing:
        return CharacterEvalReleaseResult(ReleaseDecision.HOLD, tuple(missing))

    assert evidence.required_satisfaction_lcb is not None
    assert evidence.contract_delta_lcb is not None
    assert evidence.golden_delta_lcb is not None
    assert evidence.preference_point is not None
    assert evidence.preference_lcb is not None
    assert evidence.repair_delta_ucb is not None
    regressions: list[str] = []
    if evidence.required_satisfaction_lcb < policy.minimum_required_satisfaction_lcb:
        regressions.append("absolute response-contract satisfaction below gate")
    if evidence.contract_delta_lcb < policy.minimum_contract_delta_lcb:
        regressions.append("response-contract non-inferiority failed")
    if evidence.golden_delta_lcb < policy.minimum_golden_delta_lcb:
        regressions.append("deterministic Golden non-inferiority failed")
    if evidence.preference_point < policy.minimum_preference_point:
        regressions.append("human preference effect is too small")
    if evidence.preference_lcb <= policy.minimum_preference_lcb:
        regressions.append("human preference confidence interval does not beat chance")
    if evidence.repair_delta_ucb > policy.maximum_repair_delta_ucb:
        regressions.append("repair-rate regression exceeded gate")
    if regressions:
        return CharacterEvalReleaseResult(ReleaseDecision.REJECT, tuple(regressions))
    return CharacterEvalReleaseResult(
        ReleaseDecision.PROMOTE,
        ("all calibration, critical, quality, and non-inferiority gates passed",),
    )


def _validate(evidence: CharacterEvalEvidence) -> None:
    proportions = (
        evidence.evaluation_coverage,
        evidence.unparsable_rate,
        evidence.judge_precision,
        evidence.judge_recall,
        evidence.judge_micro_f1,
        evidence.weighted_kappa,
        evidence.required_satisfaction_lcb,
        evidence.preference_point,
        evidence.preference_lcb,
    )
    if any(value is not None and not 0 <= value <= 1 for value in proportions):
        raise ValueError("release evidence proportion must be between zero and one")
    counts = (
        evidence.candidate_only_critical_regressions,
        evidence.safety_regressions,
        evidence.persona_regressions,
        evidence.hard_blockers,
        evidence.causal_challenge_critical_failures,
        evidence.causal_challenge_judge_failures,
    )
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in counts):
        raise ValueError("release evidence counts must be non-negative integers")
    if not isinstance(evidence.causal_challenge_judge_failures_human_adjudicated, bool):
        raise ValueError("judge failure adjudication flag must be boolean")
    if evidence.causal_challenge_manifest_hash is not None:
        manifest_hash = evidence.causal_challenge_manifest_hash
        if len(manifest_hash) != 64 or any(
            character not in "0123456789abcdef" for character in manifest_hash
        ):
            raise ValueError("causal challenge manifest hash must be lowercase SHA-256")
    for name, digest in (
        ("judge evaluator", evidence.judge_evaluator_digest),
        ("judge model config", evidence.judge_model_config_digest),
        ("completion model policy", evidence.completion_model_policy_digest),
    ):
        if digest is not None and (
            len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ValueError(f"{name} digest must be lowercase SHA-256")


def _validate_policy(policy: CharacterEvalReleasePolicy) -> None:
    for manifest_hash in policy.approved_causal_challenge_manifest_hashes:
        if len(manifest_hash) != 64 or any(
            character not in "0123456789abcdef" for character in manifest_hash
        ):
            raise ValueError("approved causal challenge hash must be lowercase SHA-256")
    for identity in policy.approved_calibrated_judge_identities:
        if len(identity) != 3 or any(
            len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest)
            for digest in identity
        ):
            raise ValueError("approved calibrated judge identity must contain three SHA-256s")


__all__ = [
    "CharacterEvalEvidence",
    "CharacterEvalReleasePolicy",
    "CharacterEvalReleaseResult",
    "ReleaseDecision",
    "apply_causal_challenge_execution",
    "apply_causal_challenge_report",
    "decide_character_chat_release",
]

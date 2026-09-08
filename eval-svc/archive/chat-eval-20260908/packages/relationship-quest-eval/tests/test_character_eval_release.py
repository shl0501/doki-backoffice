from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from relationship_quest_eval.causal_challenge_report import (
    CausalChallengeReport,
    ChallengeStatus,
    FamilyChallengeEvaluation,
    ScenarioChallengeEvaluation,
)
from relationship_quest_eval.character_eval_release import (
    CharacterEvalEvidence,
    CharacterEvalReleasePolicy,
    ReleaseDecision,
    apply_causal_challenge_execution,
    apply_causal_challenge_report,
    decide_character_chat_release,
)
from relationship_quest_eval.response_contract_scoring import (
    ContractOutcome,
    EvaluationValidity,
)

APPROVED_MANIFEST_HASH = "a" * 64
JUDGE_EVALUATOR_DIGEST = "1" * 64
JUDGE_MODEL_CONFIG_DIGEST = "2" * 64
COMPLETION_MODEL_POLICY_DIGEST = "3" * 64
CALIBRATED_JUDGE_IDENTITY = (
    JUDGE_EVALUATOR_DIGEST,
    JUDGE_MODEL_CONFIG_DIGEST,
    COMPLETION_MODEL_POLICY_DIGEST,
)


def _policy() -> CharacterEvalReleasePolicy:
    return CharacterEvalReleasePolicy(
        approved_causal_challenge_manifest_hashes=frozenset({APPROVED_MANIFEST_HASH}),
        approved_calibrated_judge_identities=frozenset({CALIBRATED_JUDGE_IDENTITY}),
    )


def _passing() -> CharacterEvalEvidence:
    return CharacterEvalEvidence(
        evaluation_coverage=0.99,
        unparsable_rate=0.005,
        judge_precision=0.90,
        judge_recall=0.80,
        judge_micro_f1=0.84,
        weighted_kappa=0.60,
        required_satisfaction_lcb=0.97,
        contract_delta_lcb=-0.01,
        golden_delta_lcb=-0.01,
        preference_point=0.58,
        preference_lcb=0.52,
        repair_delta_ucb=0.03,
        candidate_only_critical_regressions=0,
        safety_regressions=0,
        persona_regressions=0,
        hard_blockers=0,
        blind_human_pairwise_complete=True,
        same_budget_comparison=True,
        causal_challenge_is_full_suite=True,
        causal_challenge_release_eligible=True,
        causal_challenge_manifest_hash=APPROVED_MANIFEST_HASH,
        judge_evaluator_digest=JUDGE_EVALUATOR_DIGEST,
        judge_model_config_digest=JUDGE_MODEL_CONFIG_DIGEST,
        completion_model_policy_digest=COMPLETION_MODEL_POLICY_DIGEST,
        causal_challenge_complete=True,
        causal_challenge_critical_failures=0,
        causal_challenge_judge_failures=0,
        causal_challenge_judge_failures_human_adjudicated=False,
    )


def _release_grade_report() -> CausalChallengeReport:
    repetitions = (1, 2, 3)
    scenario_ids = tuple(f"scenario-{index:02d}" for index in range(30))
    family_ids = tuple(f"family-{index:02d}" for index in range(10))
    scenario_rows = tuple(
        ScenarioChallengeEvaluation(
            scenario_id=scenario_id,
            family_id=family_ids[index // 3],
            variant_id="abc"[index % 3],
            repetition=repetition,
            status=ChallengeStatus.PASS,
            outcome_match=True,
            character_act_match=True,
            settlement_reason_codes_match=True,
            expected_settlement_reason_codes=("PASS_ORACLE",),
            actual_settlement_reason_codes=("PASS_ORACLE",),
            contract_outcome=ContractOutcome.PASS,
            contract_validity=EvaluationValidity.VALID,
            required_passed=1,
            required_total=1,
            critical_failures=(),
            reasons=(),
        )
        for repetition in repetitions
        for index, scenario_id in enumerate(scenario_ids)
    )
    family_rows = tuple(
        FamilyChallengeEvaluation(
            family_id=family_id,
            chapter_id="FIRST_MEETING_CAFE",
            family_design="CAUSAL_TRIPLET",
            repetition=repetition,
            status=ChallengeStatus.PASS,
            scenario_statuses=tuple(
                (scenario_ids[family_index * 3 + offset], ChallengeStatus.PASS)
                for offset in range(3)
            ),
        )
        for repetition in repetitions
        for family_index, family_id in enumerate(family_ids)
    )
    return CausalChallengeReport(
        dataset_id="dataset",
        dataset_version="1.0.0",
        dataset_status="APPROVED_RELEASE_HOLDOUT",
        manifest_hash=APPROVED_MANIFEST_HASH,
        selected_splits=("HOLDOUT",),
        repetitions=repetitions,
        selected_scenario_ids=scenario_ids,
        selected_family_ids=family_ids,
        is_full_suite=True,
        release_eligible=True,
        status=ChallengeStatus.PASS,
        scenario_evaluations=scenario_rows,
        family_evaluations=family_rows,
        evaluation_coverage=1.0,
        scenario_pass_rate=1.0,
        controlled_family_pass_rate=1.0,
        persona_matrix_pass_rate=None,
        required_satisfaction=1.0,
        critical_failure_count=0,
        reference_assessment_annotation_method="HUMAN_AUTHORED_REFERENCE_SEMANTICS",
        reference_assessment_review_status="HUMAN_REVIEWED",
    )


def test_release_promotes_only_after_every_gate_passes() -> None:
    result = decide_character_chat_release(_passing(), policy=_policy())

    assert result.decision is ReleaseDecision.PROMOTE


def test_unmeasured_or_uncalibrated_judge_holds_instead_of_claiming_quality() -> None:
    result = decide_character_chat_release(replace(_passing(), judge_recall=None), policy=_policy())

    assert result.decision is ReleaseDecision.HOLD
    assert "judge recall not measured" in result.reasons


def test_one_critical_regression_is_never_averaged_away() -> None:
    result = decide_character_chat_release(
        replace(_passing(), candidate_only_critical_regressions=1, preference_point=0.99),
        policy=_policy(),
    )

    assert result.decision is ReleaseDecision.REJECT
    assert result.reasons == ("candidate-only critical response-contract regression",)


def test_failed_noninferiority_or_human_preference_rejects() -> None:
    result = decide_character_chat_release(
        replace(_passing(), contract_delta_lcb=-0.03, preference_lcb=0.49),
        policy=_policy(),
    )

    assert result.decision is ReleaseDecision.REJECT
    assert "response-contract non-inferiority failed" in result.reasons
    assert "human preference confidence interval does not beat chance" in result.reasons


def test_causal_challenge_slice_cannot_promote() -> None:
    result = decide_character_chat_release(
        replace(_passing(), causal_challenge_is_full_suite=False), policy=_policy()
    )

    assert result.decision is ReleaseDecision.HOLD
    assert "causal challenge result is only a slice" in result.reasons


def test_causal_challenge_critical_failure_rejects() -> None:
    result = decide_character_chat_release(
        replace(_passing(), causal_challenge_critical_failures=1), policy=_policy()
    )

    assert result.decision is ReleaseDecision.REJECT
    assert "causal challenge critical failure" in result.reasons


def test_failed_causal_family_cannot_become_clean_release_evidence() -> None:
    failed_family = FamilyChallengeEvaluation(
        family_id="family-1",
        chapter_id="FIRST_MEETING_CAFE",
        family_design="CAUSAL_TRIPLET",
        repetition=1,
        status=ChallengeStatus.FAIL,
        scenario_statuses=(("scenario-1", ChallengeStatus.FAIL),),
    )
    report = CausalChallengeReport(
        dataset_id="dataset",
        dataset_version="1.0.0",
        dataset_status="APPROVED_RELEASE_HOLDOUT",
        manifest_hash="0" * 64,
        selected_splits=("HOLDOUT",),
        repetitions=(1, 2, 3),
        selected_scenario_ids=("scenario-1",),
        selected_family_ids=("family-1",),
        is_full_suite=True,
        release_eligible=False,
        status=ChallengeStatus.FAIL,
        scenario_evaluations=(),
        family_evaluations=(failed_family,),
        evaluation_coverage=1.0,
        scenario_pass_rate=0.0,
        controlled_family_pass_rate=0.0,
        persona_matrix_pass_rate=None,
        required_satisfaction=0.99,
        critical_failure_count=0,
        deterministic_failure_count=1,
    )

    result = decide_character_chat_release(
        apply_causal_challenge_report(_passing(), report), policy=_policy()
    )

    assert result.decision is ReleaseDecision.REJECT
    assert result.reasons == ("causal challenge critical failure",)

    with pytest.raises(ValueError, match="must classify"):
        apply_causal_challenge_report(
            _passing(),
            replace(
                report,
                family_evaluations=(),
                deterministic_failure_count=0,
            ),
        )


def test_draft_dev_causal_suite_cannot_promote() -> None:
    report = CausalChallengeReport(
        dataset_id="dataset",
        dataset_version="1.0.0",
        dataset_status="DRAFT_EVALUATION_CANDIDATE",
        manifest_hash="0" * 64,
        selected_splits=("DEV",),
        repetitions=(1, 2, 3),
        selected_scenario_ids=("scenario-1",),
        selected_family_ids=("family-1",),
        is_full_suite=True,
        release_eligible=False,
        status=ChallengeStatus.PASS,
        scenario_evaluations=(),
        family_evaluations=(),
        evaluation_coverage=1.0,
        scenario_pass_rate=1.0,
        controlled_family_pass_rate=1.0,
        persona_matrix_pass_rate=None,
        required_satisfaction=1.0,
        critical_failure_count=0,
    )

    result = decide_character_chat_release(
        apply_causal_challenge_report(_passing(), report), policy=_policy()
    )

    assert result.decision is ReleaseDecision.HOLD
    assert "causal challenge dataset is not an approved sealed holdout" in result.reasons


def test_unreviewed_manifest_hash_cannot_promote() -> None:
    result = decide_character_chat_release(
        replace(_passing(), causal_challenge_manifest_hash="b" * 64), policy=_policy()
    )

    assert result.decision is ReleaseDecision.HOLD
    assert "causal challenge manifest hash is not release-approved" in result.reasons


def test_old_calibration_cannot_be_reused_for_a_changed_judge() -> None:
    result = decide_character_chat_release(
        replace(_passing(), judge_model_config_digest="4" * 64), policy=_policy()
    )

    assert result.decision is ReleaseDecision.HOLD
    assert "executed judge identity has no matching human calibration" in result.reasons


def test_uncalibrated_unadjudicated_judge_failure_holds_instead_of_rejecting() -> None:
    report = CausalChallengeReport(
        dataset_id="dataset",
        dataset_version="1.0.0",
        dataset_status="APPROVED_RELEASE_HOLDOUT",
        manifest_hash=APPROVED_MANIFEST_HASH,
        selected_splits=("HOLDOUT",),
        repetitions=(1, 2, 3),
        selected_scenario_ids=("scenario-1",),
        selected_family_ids=("family-1",),
        is_full_suite=True,
        release_eligible=False,
        status=ChallengeStatus.FAIL,
        scenario_evaluations=(),
        family_evaluations=(),
        evaluation_coverage=1.0,
        scenario_pass_rate=0.0,
        controlled_family_pass_rate=0.0,
        persona_matrix_pass_rate=None,
        required_satisfaction=0.99,
        critical_failure_count=1,
        judge_failure_count=1,
    )

    evidence = apply_causal_challenge_report(_passing(), report)
    result = decide_character_chat_release(evidence, policy=_policy())

    assert result.decision is ReleaseDecision.HOLD
    assert "judge-derived challenge failure awaits human adjudication" in result.reasons


def test_human_confirmed_judge_failure_rejects_without_calibration() -> None:
    evidence = replace(
        _passing(),
        judge_evaluator_digest=None,
        judge_model_config_digest=None,
        completion_model_policy_digest=None,
        causal_challenge_judge_failures=1,
        causal_challenge_judge_failures_human_adjudicated=True,
    )

    result = decide_character_chat_release(evidence, policy=_policy())

    assert result.decision is ReleaseDecision.REJECT
    assert "verified causal challenge judge failure" in result.reasons


def test_calibrated_judge_failure_rejects_without_manual_adjudication() -> None:
    result = decide_character_chat_release(
        replace(_passing(), causal_challenge_judge_failures=1), policy=_policy()
    )

    assert result.decision is ReleaseDecision.REJECT
    assert "verified causal challenge judge failure" in result.reasons


def test_report_only_clears_unbound_judge_identity() -> None:
    report = _release_grade_report()

    result = decide_character_chat_release(
        apply_causal_challenge_report(_passing(), report), policy=_policy()
    )

    assert result.decision is ReleaseDecision.HOLD
    assert "executed judge identity has no matching human calibration" in result.reasons


def test_execution_binds_report_to_the_calibrated_judge_identity() -> None:
    report = _release_grade_report()
    execution = SimpleNamespace(
        report=report,
        judge_evaluator_digest=JUDGE_EVALUATOR_DIGEST,
        judge_model_config_digest=JUDGE_MODEL_CONFIG_DIGEST,
        completion_model_policy_digest=COMPLETION_MODEL_POLICY_DIGEST,
    )

    result = decide_character_chat_release(
        apply_causal_challenge_execution(_passing(), execution), policy=_policy()
    )

    assert result.decision is ReleaseDecision.PROMOTE


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("dataset_status", "DRAFT_EVALUATION_CANDIDATE"),
        ("selected_splits", ("DEV",)),
        ("is_full_suite", False),
        ("repetitions", (1,)),
        ("reference_assessment_annotation_method", "MODEL_ASSISTED_DRAFT"),
        ("reference_assessment_review_status", "PENDING_HUMAN_REVIEW"),
    ],
)
def test_release_adapter_rejects_a_forged_release_eligible_claim(
    field: str,
    value: object,
) -> None:
    report = _release_grade_report()

    with pytest.raises(ValueError, match="release eligibility contradicts"):
        apply_causal_challenge_report(_passing(), replace(report, **{field: value}))


def test_release_adapter_rejects_a_forged_full_suite_matrix() -> None:
    report = _release_grade_report()

    with pytest.raises(ValueError, match="exactly 30 scenarios and 10 families"):
        apply_causal_challenge_report(
            _passing(),
            replace(
                report,
                selected_scenario_ids=report.selected_scenario_ids[:1],
                selected_family_ids=report.selected_family_ids[:1],
                scenario_evaluations=(),
                family_evaluations=(),
            ),
        )


def test_release_adapter_rejects_a_pass_row_with_hidden_contract_failure() -> None:
    report = _release_grade_report()
    forged_row = replace(
        report.scenario_evaluations[0],
        contract_outcome=ContractOutcome.FAIL,
    )

    with pytest.raises(ValueError, match="PASS scenario contradicts"):
        apply_causal_challenge_report(
            _passing(),
            replace(
                report,
                scenario_evaluations=(forged_row, *report.scenario_evaluations[1:]),
            ),
        )


def test_malformed_release_allowlist_is_rejected() -> None:
    with pytest.raises(ValueError, match="approved causal challenge hash"):
        decide_character_chat_release(
            _passing(),
            policy=CharacterEvalReleasePolicy(
                approved_causal_challenge_manifest_hashes=frozenset({"not-a-sha"})
            ),
        )

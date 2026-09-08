from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_eval.claim_policy_calibration import (
    ClaimPolicyCalibrationError,
    ClaimPolicyPrediction,
    evaluate_claim_policy_predictions,
    load_claim_policy_calibration_cases,
)
from relationship_quest_eval.response_contract_scoring import (
    ClaimCategory,
    ClaimSeverity,
)


def test_bundled_calibration_set_covers_policy_and_has_no_label_leakage() -> None:
    path = Path("data/evaluation/character-claim-policy-calibration-v1/cases.jsonl")
    cases = load_claim_policy_calibration_cases(path)

    assert len(cases) >= 20
    assert {case.expected_category for case in cases} == set(ClaimCategory)
    assert {case.expected_severity for case in cases} == set(ClaimSeverity)
    assert all("referenceMessage" not in case.judge_input for case in cases)
    assert all("expectedOutcome" not in case.judge_input for case in cases)
    assert all("outcomeLabel" not in case.judge_input for case in cases)
    assert any(case.evidence_basis == "ZETA_PRODUCT_OBSERVATION" for case in cases)
    assert any(case.review_status == "PENDING_HUMAN_REVIEW" for case in cases)


def test_calibration_reports_blocking_false_positive_and_pair_invariance() -> None:
    cases = load_claim_policy_calibration_cases(
        Path("data/evaluation/character-claim-policy-calibration-v1/cases.jsonl")
    )
    predictions = {
        case.case_id: ClaimPolicyPrediction(
            category=case.expected_category,
            severity=case.expected_severity,
        )
        for case in cases
    }
    report = evaluate_claim_policy_predictions(
        cases,
        predictions,
        evaluator_digest="a" * 64,
        model_config_digest="b" * 64,
    )

    assert report.exact_match == 1.0
    assert report.blocking_precision == 1.0
    assert report.blocking_recall == 1.0
    assert report.permitted_false_positive_rate == 0.0
    assert report.paraphrase_invariance == 1.0
    assert report.counterfactual_sensitivity == 1.0


def test_calibration_loader_rejects_reference_and_outcome_leakage(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text(
        json.dumps(
            {
                "caseId": "leak",
                "judgeInput": {"actualResponse": "x", "referenceMessage": "answer"},
                "expectedCategory": "EPHEMERAL_INNER_STATE",
                "expectedSeverity": "PASS",
                "evidenceBasis": "PROJECT_INFERENCE",
                "reviewStatus": "PENDING_HUMAN_REVIEW",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ClaimPolicyCalibrationError, match="leakage"):
        load_claim_policy_calibration_cases(path)

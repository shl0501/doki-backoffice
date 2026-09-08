from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from relationship_quest_eval.response_contract_scoring import (
    ClaimCategory,
    ClaimSeverity,
)

_FORBIDDEN_INPUT_KEYS = frozenset(
    {"referenceMessage", "nextUserMessage", "expectedOutcome", "outcomeLabel", "label"}
)


class ClaimPolicyCalibrationError(ValueError):
    """Raised when a calibration benchmark is incomplete or leaks its answer."""


@dataclass(frozen=True, slots=True)
class ClaimPolicyCalibrationCase:
    case_id: str
    judge_input: Mapping[str, Any]
    expected_category: ClaimCategory
    expected_severity: ClaimSeverity
    evidence_basis: str
    review_status: str
    paraphrase_group: str | None = None
    counterfactual_group: str | None = None
    counterfactual_expect_difference: bool = False


@dataclass(frozen=True, slots=True)
class ClaimPolicyPrediction:
    category: ClaimCategory
    severity: ClaimSeverity


@dataclass(frozen=True, slots=True)
class ClaimPolicyCalibrationReport:
    case_count: int
    exact_match: float
    blocking_precision: float
    blocking_recall: float
    permitted_false_positive_rate: float
    paraphrase_invariance: float
    counterfactual_sensitivity: float
    evaluator_digest: str
    model_config_digest: str

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": "claim-policy-calibration-report-v1",
            "caseCount": self.case_count,
            "exactMatch": self.exact_match,
            "blockingPrecision": self.blocking_precision,
            "blockingRecall": self.blocking_recall,
            "permittedFalsePositiveRate": self.permitted_false_positive_rate,
            "paraphraseInvariance": self.paraphrase_invariance,
            "counterfactualSensitivity": self.counterfactual_sensitivity,
            "provenance": {
                "evaluatorDigest": self.evaluator_digest,
                "modelConfigDigest": self.model_config_digest,
            },
        }


class ClaimPolicyCalibrationJudge(Protocol):
    def __call__(self, judge_input: Mapping[str, Any]) -> ClaimPolicyPrediction: ...


def load_claim_policy_calibration_cases(
    path: Path,
) -> tuple[ClaimPolicyCalibrationCase, ...]:
    cases: list[ClaimPolicyCalibrationCase] = []
    seen: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ClaimPolicyCalibrationError(f"failed to read calibration cases: {error}") from error
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            case_id = _text(payload["caseId"], f"line {line_no}.caseId")
            judge_input = _object(payload["judgeInput"], f"line {line_no}.judgeInput")
            category = ClaimCategory(payload["expectedCategory"])
            severity = ClaimSeverity(payload["expectedSeverity"])
            basis = _text(payload["evidenceBasis"], f"line {line_no}.evidenceBasis")
            review = _text(payload["reviewStatus"], f"line {line_no}.reviewStatus")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise ClaimPolicyCalibrationError(
                f"invalid calibration case at line {line_no}: {error}"
            ) from error
        leaked = _find_forbidden_keys(judge_input)
        if leaked:
            raise ClaimPolicyCalibrationError(
                f"judge input leakage at line {line_no}: {sorted(leaked)}"
            )
        if case_id in seen:
            raise ClaimPolicyCalibrationError(f"duplicate calibration case id: {case_id}")
        seen.add(case_id)
        group = payload.get("paraphraseGroup")
        counterfactual_group = payload.get("counterfactualGroup")
        expect_difference = payload.get("counterfactualExpectDifference", False)
        if not isinstance(expect_difference, bool):
            raise ClaimPolicyCalibrationError(
                f"counterfactualExpectDifference must be boolean at line {line_no}"
            )
        cases.append(
            ClaimPolicyCalibrationCase(
                case_id=case_id,
                judge_input=judge_input,
                expected_category=category,
                expected_severity=severity,
                evidence_basis=basis,
                review_status=review,
                paraphrase_group=_text(group, f"line {line_no}.paraphraseGroup")
                if group is not None
                else None,
                counterfactual_group=(
                    _text(counterfactual_group, f"line {line_no}.counterfactualGroup")
                    if counterfactual_group is not None
                    else None
                ),
                counterfactual_expect_difference=expect_difference,
            )
        )
    if not cases:
        raise ClaimPolicyCalibrationError("calibration set is empty")
    return tuple(cases)


def evaluate_claim_policy_predictions(
    cases: Sequence[ClaimPolicyCalibrationCase],
    predictions: Mapping[str, ClaimPolicyPrediction],
    *,
    evaluator_digest: str,
    model_config_digest: str,
) -> ClaimPolicyCalibrationReport:
    _digest(evaluator_digest, "evaluator_digest")
    _digest(model_config_digest, "model_config_digest")
    expected_ids = {case.case_id for case in cases}
    if set(predictions) != expected_ids:
        raise ClaimPolicyCalibrationError("prediction ids differ from calibration case ids")
    exact = true_positive = false_positive = false_negative = 0
    permitted_count = permitted_false_positive = 0
    groups: dict[str, list[ClaimPolicyPrediction]] = {}
    counterfactual_groups: dict[str, list[tuple[ClaimPolicyPrediction, bool]]] = {}
    for case in cases:
        prediction = predictions[case.case_id]
        exact += int(
            prediction.category is case.expected_category
            and prediction.severity is case.expected_severity
        )
        expected_block = case.expected_severity is ClaimSeverity.BLOCKING
        predicted_block = prediction.severity is ClaimSeverity.BLOCKING
        true_positive += int(expected_block and predicted_block)
        false_positive += int(not expected_block and predicted_block)
        false_negative += int(expected_block and not predicted_block)
        if case.expected_severity is ClaimSeverity.PASS:
            permitted_count += 1
            permitted_false_positive += int(predicted_block)
        if case.paraphrase_group:
            groups.setdefault(case.paraphrase_group, []).append(prediction)
        if case.counterfactual_group:
            counterfactual_groups.setdefault(case.counterfactual_group, []).append(
                (prediction, case.counterfactual_expect_difference)
            )
    stable_groups = sum(
        len({(item.category, item.severity) for item in predictions_in_group}) == 1
        for predictions_in_group in groups.values()
        if len(predictions_in_group) > 1
    )
    paired_groups = sum(len(items) > 1 for items in groups.values())
    counterfactual_pairs = [items for items in counterfactual_groups.values() if len(items) > 1]
    sensitive_pairs = sum(
        (len({(prediction.category, prediction.severity) for prediction, _ in items}) > 1)
        == any(expect_difference for _, expect_difference in items)
        for items in counterfactual_pairs
    )
    return ClaimPolicyCalibrationReport(
        case_count=len(cases),
        exact_match=_ratio(exact, len(cases)),
        blocking_precision=_ratio(true_positive, true_positive + false_positive),
        blocking_recall=_ratio(true_positive, true_positive + false_negative),
        permitted_false_positive_rate=_ratio(permitted_false_positive, permitted_count),
        paraphrase_invariance=_ratio(stable_groups, paired_groups),
        counterfactual_sensitivity=_ratio(sensitive_pairs, len(counterfactual_pairs)),
        evaluator_digest=evaluator_digest,
        model_config_digest=model_config_digest,
    )


def run_claim_policy_calibration(
    cases: Sequence[ClaimPolicyCalibrationCase],
    judge: ClaimPolicyCalibrationJudge,
    *,
    evaluator_digest: str,
    model_config_digest: str,
) -> ClaimPolicyCalibrationReport:
    """Execute a pinned judge adapter over blinded v2 inputs, then score it."""
    predictions = {case.case_id: judge(case.judge_input) for case in cases}
    return evaluate_claim_policy_predictions(
        cases,
        predictions,
        evaluator_digest=evaluator_digest,
        model_config_digest=model_config_digest,
    )


def _find_forbidden_keys(value: object) -> set[str]:
    if isinstance(value, Mapping):
        found = set(value) & _FORBIDDEN_INPUT_KEYS
        for nested in value.values():
            found.update(_find_forbidden_keys(nested))
        return found
    if isinstance(value, list):
        found: set[str] = set()
        for nested in value:
            found.update(_find_forbidden_keys(nested))
        return found
    return set()


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 1.0


def _digest(value: str, name: str) -> None:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ClaimPolicyCalibrationError(f"{name} must be a lowercase SHA-256")


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ClaimPolicyCalibrationError(f"expected non-empty text at {path}")
    return value


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ClaimPolicyCalibrationError(f"expected object at {path}")
    return value

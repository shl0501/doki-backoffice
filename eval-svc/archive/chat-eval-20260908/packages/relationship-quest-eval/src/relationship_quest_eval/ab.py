from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

from relationship_quest_eval.live import LiveEvaluationOutcome
from relationship_quest_eval.models import GoldenDatasetSnapshot

AB_EVALUATION_SCHEMA_VERSION = "ab-evaluation-v1"
BLIND_REVIEW_SCHEMA_VERSION = "blind-ab-review-v1"


def build_ab_comparison(
    *,
    experiment_id: str,
    hypothesis: str,
    baseline: LiveEvaluationOutcome,
    candidate: LiveEvaluationOutcome,
) -> dict[str, Any]:
    """Build a paired deterministic comparison without claiming prompt promotion."""

    if not experiment_id.strip() or not hypothesis.strip():
        raise ValueError("A/B experiment id and hypothesis must not be empty")
    _assert_comparable(baseline, candidate)
    baseline_by_key = _results_by_key(baseline)
    candidate_by_key = _results_by_key(candidate)
    if set(baseline_by_key) != set(candidate_by_key):
        raise ValueError("A/B arms do not contain the same case and repetition pairs")

    pairs: list[dict[str, Any]] = []
    pair_outcomes: Counter[str] = Counter()
    for key in sorted(baseline_by_key):
        baseline_result = baseline_by_key[key]
        candidate_result = candidate_by_key[key]
        baseline_pass = _deterministic_pass(baseline_result)
        candidate_pass = _deterministic_pass(candidate_result)
        if baseline_pass and not candidate_pass:
            outcome = "CANDIDATE_REGRESSION"
        elif candidate_pass and not baseline_pass:
            outcome = "CANDIDATE_WIN"
        elif candidate_pass:
            outcome = "TIE_PASS"
        else:
            outcome = "TIE_FAIL"
        pair_outcomes[outcome] += 1
        pairs.append(
            {
                "caseId": key[0],
                "repetition": key[1],
                "outcome": outcome,
                "baseline": _paired_result(baseline_result),
                "candidate": _paired_result(candidate_result),
            }
        )

    baseline_metrics = _arm_metrics(baseline)
    candidate_metrics = _arm_metrics(candidate)
    regression_count = pair_outcomes["CANDIDATE_REGRESSION"]
    candidate_blocking = candidate_metrics["blockingViolationCount"]
    candidate_generation_failures = candidate_metrics["generationFailureCount"]
    measurable_improvement = bool(
        pair_outcomes["CANDIDATE_WIN"]
        or candidate_metrics["repairAttemptCount"] < baseline_metrics["repairAttemptCount"]
        or candidate_metrics["deterministicPassRate"] > baseline_metrics["deterministicPassRate"]
    )
    baseline_selection = baseline.run_config["selection"]
    dataset_item_count = baseline.run_config.get("observability", {}).get("datasetItemCount")
    full_dataset_selected = bool(
        isinstance(dataset_item_count, int)
        and len(baseline_selection["caseIds"]) == dataset_item_count
    )
    full_protocol_complete = bool(full_dataset_selected and baseline_selection["repetitions"] >= 3)
    if regression_count or candidate_blocking or candidate_generation_failures:
        recommendation = "REJECT_CANDIDATE"
    elif measurable_improvement and full_protocol_complete:
        recommendation = "READY_FOR_QUALITY_REVIEW"
    elif measurable_improvement and full_dataset_selected:
        recommendation = "ADVANCE_TO_DEV_X3"
    elif measurable_improvement:
        recommendation = "ADVANCE_TO_FULL_DEV"
    else:
        recommendation = "NO_SIGNAL"
    promotion_blockers = [
        "LLM Judge quality rubric scores are not collected",
        "blind human review is not completed",
    ]
    if not full_protocol_complete:
        promotion_blockers.insert(0, "full DEV x3 protocol is not completed")

    return {
        "schemaVersion": AB_EVALUATION_SCHEMA_VERSION,
        "experimentId": experiment_id,
        "hypothesis": hypothesis,
        "dataset": baseline.run_config["dataset"],
        "model": baseline.run_config["model"],
        "selection": baseline_selection,
        "arms": {
            "baseline": {
                "prompt": baseline.run_config["prompt"],
                "summary": baseline_metrics,
                "langfuseDatasetRuns": baseline.summary.get("langfuseDatasetRuns", []),
            },
            "candidate": {
                "prompt": candidate.run_config["prompt"],
                "summary": candidate_metrics,
                "langfuseDatasetRuns": candidate.summary.get("langfuseDatasetRuns", []),
            },
        },
        "pairedOutcomeCounts": dict(sorted(pair_outcomes.items())),
        "pairs": pairs,
        "automaticRecommendation": recommendation,
        "promotionEligible": False,
        "promotionBlockers": promotion_blockers,
        "artifacts": {
            "baseline": "baseline/",
            "candidate": "candidate/",
            "blindReview": "blind-review.jsonl",
            "reviewKey": "review-key.json",
            "comparison": "comparison.json",
        },
    }


def write_ab_artifacts(
    *,
    output_directory: Path,
    comparison: dict[str, Any],
    snapshot: GoldenDatasetSnapshot,
    baseline: LiveEvaluationOutcome,
    candidate: LiveEvaluationOutcome,
    blind_seed: int,
) -> None:
    """Write the comparison and a separately keyed blind-review packet."""

    baseline_payloads = _final_payloads(baseline.output_directory / "raw-generations.jsonl")
    candidate_payloads = _final_payloads(candidate.output_directory / "raw-generations.jsonl")
    cases = {case.case_id: case for case in snapshot.cases}
    randomizer = random.Random(blind_seed)
    review_rows: list[dict[str, Any]] = []
    review_key: list[dict[str, Any]] = []
    for pair in comparison["pairs"]:
        case_id = pair["caseId"]
        repetition = pair["repetition"]
        key = (case_id, repetition)
        case = cases[case_id]
        baseline_is_a = bool(randomizer.getrandbits(1))
        arm_a = "baseline" if baseline_is_a else "candidate"
        arm_b = "candidate" if baseline_is_a else "baseline"
        payload_a = baseline_payloads.get(key) if baseline_is_a else candidate_payloads.get(key)
        payload_b = candidate_payloads.get(key) if baseline_is_a else baseline_payloads.get(key)
        pair_id = f"{case_id}::r{repetition}"
        review_rows.append(
            {
                "schemaVersion": BLIND_REVIEW_SCHEMA_VERSION,
                "pairId": pair_id,
                "caseId": case_id,
                "repetition": repetition,
                "context": {
                    "chapterId": case.chapter_id,
                    "sceneKey": case.scene_key,
                    "relationshipStage": case.relationship_stage,
                    "recentHistory": [message.as_dict() for message in case.recent_history],
                    "userMessage": case.user_message,
                },
                "rubric": list(case.rubric),
                "personaExpectations": list(case.persona_expectations),
                "responseA": payload_a,
                "responseB": payload_b,
            }
        )
        review_key.append(
            {
                "pairId": pair_id,
                "responseAArm": arm_a,
                "responseBArm": arm_b,
            }
        )

    _write_json(output_directory / "comparison.json", comparison)
    _write_jsonl(output_directory / "blind-review.jsonl", review_rows)
    _write_json(
        output_directory / "review-key.json",
        {
            "schemaVersion": BLIND_REVIEW_SCHEMA_VERSION,
            "warning": "Keep this mapping away from reviewers until scoring is complete.",
            "pairs": review_key,
        },
    )


def _assert_comparable(baseline: LiveEvaluationOutcome, candidate: LiveEvaluationOutcome) -> None:
    baseline_dataset = baseline.run_config["dataset"]
    candidate_dataset = candidate.run_config["dataset"]
    if baseline_dataset != candidate_dataset:
        raise ValueError("A/B arms use different dataset snapshots")
    if baseline.run_config["model"] != candidate.run_config["model"]:
        raise ValueError("A/B arms use different model configurations")
    baseline_selection = baseline.run_config["selection"]
    candidate_selection = candidate.run_config["selection"]
    for field in ("split", "caseIds", "repetitions", "orderSeed", "plannedExecutions"):
        if baseline_selection[field] != candidate_selection[field]:
            raise ValueError(f"A/B arm selection differs: {field}")
    if (
        baseline.run_config["prompt"]["bundleDigest"]
        == candidate.run_config["prompt"]["bundleDigest"]
    ):
        raise ValueError("A/B prompt bundles must have different digests")


def _results_by_key(outcome: LiveEvaluationOutcome) -> dict[tuple[str, int], dict[str, Any]]:
    result: dict[tuple[str, int], dict[str, Any]] = {}
    for item in outcome.case_results:
        key = (item["caseId"], item["repetition"])
        if key in result:
            raise ValueError(f"duplicate A/B case result: {key}")
        result[key] = item
    return result


def _deterministic_pass(result: dict[str, Any]) -> bool:
    evaluation = result.get("deterministicEvaluation")
    return bool(
        result.get("status") == "COMPLETED"
        and isinstance(evaluation, dict)
        and evaluation.get("deterministicStatus") == "PASS"
    )


def _paired_result(result: dict[str, Any]) -> dict[str, Any]:
    evaluation = result.get("deterministicEvaluation")
    return {
        "status": result.get("status"),
        "deterministicStatus": (
            evaluation.get("deterministicStatus") if isinstance(evaluation, dict) else None
        ),
        "blockingViolations": (
            evaluation.get("blockingViolations", []) if isinstance(evaluation, dict) else []
        ),
        "qualityViolations": (
            evaluation.get("qualityViolations", []) if isinstance(evaluation, dict) else []
        ),
        "repairAttempted": bool(result.get("repairAttempted")),
        "attemptCount": result.get("attemptCount"),
        "latencyMs": result.get("latencyMs"),
        "timeToFirstTokenMs": result.get("timeToFirstTokenMs"),
        "providerLatencyMs": result.get("providerLatencyMs"),
        "traceId": result.get("traceId"),
        "traceUrl": result.get("traceUrl"),
    }


def _arm_metrics(outcome: LiveEvaluationOutcome) -> dict[str, Any]:
    results = outcome.case_results
    pass_count = sum(_deterministic_pass(result) for result in results)
    repair_count = sum(bool(result.get("repairAttempted")) for result in results)
    blocking_count = 0
    quality_count = 0
    for result in results:
        evaluation = result.get("deterministicEvaluation")
        if not isinstance(evaluation, dict):
            continue
        blocking_count += len(evaluation.get("blockingViolations", []))
        quality_count += len(evaluation.get("qualityViolations", []))
    total = len(results)
    return {
        "runId": outcome.summary["runId"],
        "runStatus": outcome.summary["runStatus"],
        "executionCount": total,
        "deterministicPassCount": pass_count,
        "deterministicPassRate": pass_count / total if total else 0.0,
        "generationFailureCount": sum(result.get("status") != "COMPLETED" for result in results),
        "blockingViolationCount": blocking_count,
        "qualityViolationCount": quality_count,
        "repairAttemptCount": repair_count,
        "repairAttemptRate": repair_count / total if total else 0.0,
        "providerAttemptCount": outcome.summary["providerAttemptCount"],
        "usageTotals": outcome.summary["usageTotals"],
        "latencyMs": outcome.summary["latencyMs"],
        "timeToFirstTokenMs": outcome.summary["timeToFirstTokenMs"],
        "providerLatencyMs": outcome.summary["providerLatencyMs"],
        "violationTaxonomy": outcome.summary["violationTaxonomy"],
    }


def _final_payloads(path: Path) -> dict[tuple[str, int], dict[str, Any]]:
    payloads: dict[tuple[str, int], dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        payload = record.get("payload")
        if isinstance(payload, dict):
            payloads[(record["caseId"], record["repetition"])] = payload
    return payloads


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _write_jsonl(path: Path, payloads: list[dict[str, Any]]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        for payload in payloads:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            handle.write("\n")

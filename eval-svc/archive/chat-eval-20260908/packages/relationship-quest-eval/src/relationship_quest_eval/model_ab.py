from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from relationship_quest_eval.live import LiveEvaluationOutcome
from relationship_quest_eval.models import GoldenDatasetSnapshot

MODEL_AB_EVALUATION_SCHEMA_VERSION = "model-ab-evaluation-v1"
MODEL_AB_QUALITY_REVIEW_SCHEMA_VERSION = "model-ab-quality-review-v1"


def build_model_ab_comparison(
    *,
    experiment_id: str,
    hypothesis: str,
    baseline: LiveEvaluationOutcome,
    candidate: LiveEvaluationOutcome,
    ttft_p50_improvement_threshold: float = 0.20,
    maximum_repair_rate_regression: float = 0.05,
) -> dict[str, Any]:
    """Compare two reasoning-effort arms whose provider-wire prompts are identical."""

    if not experiment_id.strip() or not hypothesis.strip():
        raise ValueError("model A/B experiment id and hypothesis must not be empty")
    if not 0 <= ttft_p50_improvement_threshold <= 1:
        raise ValueError("TTFT improvement threshold must be between 0 and 1")
    if not 0 <= maximum_repair_rate_regression <= 1:
        raise ValueError("repair-rate regression threshold must be between 0 and 1")

    prompt_control = _assert_comparable(baseline, candidate)
    baseline_by_key = _results_by_key(baseline)
    candidate_by_key = _results_by_key(candidate)
    if set(baseline_by_key) != set(candidate_by_key):
        raise ValueError("model A/B arms do not contain the same case and repetition pairs")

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
    baseline_ttft_p50 = baseline_metrics["timeToFirstTokenMs"]["p50"]
    candidate_ttft_p50 = candidate_metrics["timeToFirstTokenMs"]["p50"]
    ttft_improvement = _relative_improvement(baseline_ttft_p50, candidate_ttft_p50)
    repair_rate_delta = (
        candidate_metrics["repairAttemptRate"] - baseline_metrics["repairAttemptRate"]
    )

    gates = {
        "ttftP50Improvement": {
            "threshold": ttft_p50_improvement_threshold,
            "actual": ttft_improvement,
            "passed": (
                ttft_improvement is not None
                and ttft_improvement >= ttft_p50_improvement_threshold
            ),
        },
        "deterministicPassRateNonRegression": {
            "baseline": baseline_metrics["deterministicPassRate"],
            "candidate": candidate_metrics["deterministicPassRate"],
            "passed": (
                candidate_metrics["deterministicPassRate"]
                >= baseline_metrics["deterministicPassRate"]
            ),
        },
        "repairRateRegression": {
            "maximum": maximum_repair_rate_regression,
            "actual": repair_rate_delta,
            "passed": repair_rate_delta <= maximum_repair_rate_regression,
        },
        "generationAndBlockingFailures": {
            "generationFailureCount": candidate_metrics["generationFailureCount"],
            "blockingViolationCount": candidate_metrics["blockingViolationCount"],
            "passed": not (
                candidate_metrics["generationFailureCount"]
                or candidate_metrics["blockingViolationCount"]
            ),
        },
    }
    automatic_gates_passed = all(gate["passed"] for gate in gates.values())
    recommendation = (
        "READY_FOR_HUMAN_QUALITY_REVIEW"
        if automatic_gates_passed
        else "KEEP_BASELINE"
    )

    return {
        "schemaVersion": MODEL_AB_EVALUATION_SCHEMA_VERSION,
        "experimentId": experiment_id,
        "hypothesis": hypothesis,
        "dataset": baseline.run_config["dataset"],
        "selection": baseline.run_config["selection"],
        "controlledVariable": "reasoningEffort",
        "promptControl": prompt_control,
        "arms": {
            "baseline": {
                "model": baseline.run_config["model"],
                "prompt": baseline.run_config["prompt"],
                "summary": baseline_metrics,
                "langfuseDatasetRuns": baseline.summary.get("langfuseDatasetRuns", []),
            },
            "candidate": {
                "model": candidate.run_config["model"],
                "prompt": candidate.run_config["prompt"],
                "summary": candidate_metrics,
                "langfuseDatasetRuns": candidate.summary.get("langfuseDatasetRuns", []),
            },
        },
        "pairedOutcomeCounts": dict(sorted(pair_outcomes.items())),
        "pairs": pairs,
        "gates": gates,
        "automaticRecommendation": recommendation,
        "promotionEligible": False,
        "promotionBlockers": [
            "human dialogue-quality review is not completed",
            "the single-turn latency sample does not cover growing 15-turn history",
        ],
        "artifacts": {
            "baseline": "baseline/",
            "candidate": "candidate/",
            "qualityReview": "quality-review.jsonl",
            "comparison": "comparison.json",
        },
    }


def write_model_ab_artifacts(
    *,
    output_directory: Path,
    comparison: dict[str, Any],
    snapshot: GoldenDatasetSnapshot,
    baseline: LiveEvaluationOutcome,
    candidate: LiveEvaluationOutcome,
) -> None:
    """Write the comparison and a labeled packet for pragmatic human review."""

    baseline_payloads = _final_payloads(baseline.output_directory / "raw-generations.jsonl")
    candidate_payloads = _final_payloads(candidate.output_directory / "raw-generations.jsonl")
    cases = {case.case_id: case for case in snapshot.cases}
    review_rows: list[dict[str, Any]] = []
    for pair in comparison["pairs"]:
        case_id = pair["caseId"]
        repetition = pair["repetition"]
        key = (case_id, repetition)
        case = cases[case_id]
        review_rows.append(
            {
                "schemaVersion": MODEL_AB_QUALITY_REVIEW_SCHEMA_VERSION,
                "pairId": f"{case_id}::r{repetition}",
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
                "baseline": baseline_payloads.get(key),
                "candidate": candidate_payloads.get(key),
            }
        )

    _write_json(output_directory / "comparison.json", comparison)
    _write_jsonl(output_directory / "quality-review.jsonl", review_rows)


def _assert_comparable(
    baseline: LiveEvaluationOutcome,
    candidate: LiveEvaluationOutcome,
) -> dict[str, Any]:
    if baseline.run_config["dataset"] != candidate.run_config["dataset"]:
        raise ValueError("model A/B arms use different dataset snapshots")
    for field in ("split", "caseIds", "repetitions", "orderSeed", "plannedExecutions"):
        if baseline.run_config["selection"][field] != candidate.run_config["selection"][field]:
            raise ValueError(f"model A/B arm selection differs: {field}")

    baseline_prompt = baseline.run_config["prompt"]
    candidate_prompt = candidate.run_config["prompt"]
    controlled_prompt_fields = (
        "authorFrameVersion",
        "serviceContractVersion",
        "relationshipPolicyVersion",
        "personaRevision",
        "personaDigest",
        "responseSchemaVersion",
        "compilerVersion",
        "relationshipRuleSetVersion",
    )
    for field in controlled_prompt_fields:
        if baseline_prompt[field] != candidate_prompt[field]:
            raise ValueError(f"model A/B prompt component differs: {field}")

    baseline_model = baseline.run_config["model"]
    candidate_model = candidate.run_config["model"]
    controlled_model_fields = (
        "provider",
        "endpoint",
        "baseUrl",
        "apiKeyEnv",
        "configuredModel",
        "temperature",
        "maxOutputTokens",
        "timeoutSeconds",
        "maxRetries",
        "store",
        "responseDelivery",
    )
    for field in controlled_model_fields:
        if baseline_model[field] != candidate_model[field]:
            raise ValueError(f"model A/B non-effort model setting differs: {field}")
    if baseline_model["reasoningEffort"] == candidate_model["reasoningEffort"]:
        raise ValueError("model A/B reasoning efforts must differ")

    baseline_hashes = _first_prompt_hashes(baseline.output_directory / "raw-generations.jsonl")
    candidate_hashes = _first_prompt_hashes(candidate.output_directory / "raw-generations.jsonl")
    if baseline_hashes != candidate_hashes:
        raise ValueError("model A/B provider-wire first-attempt prompt hashes differ")
    return {
        "providerWirePromptHashesEqual": True,
        "controlledPromptFields": list(controlled_prompt_fields),
        "uniqueFirstAttemptPromptHashes": sorted(set(baseline_hashes.values())),
    }


def _results_by_key(outcome: LiveEvaluationOutcome) -> dict[tuple[str, int], dict[str, Any]]:
    result: dict[tuple[str, int], dict[str, Any]] = {}
    for item in outcome.case_results:
        key = (item["caseId"], item["repetition"])
        if key in result:
            raise ValueError(f"duplicate model A/B case result: {key}")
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


def _first_prompt_hashes(path: Path) -> dict[tuple[str, int], str]:
    hashes: dict[tuple[str, int], str] = {}
    for record in _read_jsonl(path):
        if record.get("attempt") != 1:
            continue
        hashes[(record["caseId"], record["repetition"])] = record["promptHash"]
    return hashes


def _final_payloads(path: Path) -> dict[tuple[str, int], dict[str, Any]]:
    payloads: dict[tuple[str, int], dict[str, Any]] = {}
    for record in _read_jsonl(path):
        payload = record.get("payload")
        if isinstance(payload, dict):
            payloads[(record["caseId"], record["repetition"])] = payload
    return payloads


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _relative_improvement(baseline: int | None, candidate: int | None) -> float | None:
    if baseline is None or candidate is None or baseline <= 0:
        return None
    return (baseline - candidate) / baseline


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _write_jsonl(path: Path, payloads: list[dict[str, Any]]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        for payload in payloads:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            handle.write("\n")

"""Deterministic aggregation over a complete frozen TURN item universe."""

from __future__ import annotations

import copy
import json
import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Never

from relationship_quest_eval.evaluation_contract import (
    EvaluationContractError,
    validate_evaluation_item,
    validate_judgment,
)
from relationship_quest_eval.paired_statistics import (
    ClusteredPairedValue,
    PairedStatisticsError,
    stratified_cluster_bootstrap,
)

REPORT_POLICY_SCHEMA_VERSION = "rqc-evaluation-report-policy-v1"
EVALUATION_REPORT_SCHEMA_VERSION = "rqc-evaluation-report-v1"


class EvaluationReportError(ValueError):
    """Raised when reporting inputs are not one frozen, predeclared evaluation."""


def _fail(message: str) -> Never:
    raise EvaluationReportError(message)


def _mapping(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        _fail(f"{path} must be an array")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{path} must be a nonempty string")
    return value


def _closed(value: Mapping[str, Any], keys: set[str], path: str) -> None:
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys)
    if missing:
        _fail(f"{path} is missing fields: {', '.join(missing)}")
    if unknown:
        _fail(f"{path} has unknown fields: {', '.join(unknown)}")


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _count_factual_response_requirement(
    counts: Counter[str], item: Mapping[str, Any]
) -> None:
    required = item.get("factualResponseRequired")
    if required is True:
        counts["factualResponseRequired"] += 1
    elif required is False:
        counts["factualResponseNotRequired"] += 1
    else:
        counts["factualResponseRequirementUnknown"] += 1


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validate_attempt_selection(value: object) -> dict[str, Any]:
    selection = _mapping(value, "policy.attemptSelection")
    _closed(selection, {"mode", "selectedAttemptIds"}, "policy.attemptSelection")
    mode = selection["mode"]
    if mode not in {"REQUIRE_SINGLE", "EXPLICIT"}:
        _fail("policy.attemptSelection.mode must be REQUIRE_SINGLE or EXPLICIT")
    selected = _mapping(
        selection["selectedAttemptIds"], "policy.attemptSelection.selectedAttemptIds"
    )
    for item_id, attempt_id in selected.items():
        _text(item_id, "selected attempt item id")
        _text(attempt_id, f"selected attempt for {item_id}")
    if mode == "REQUIRE_SINGLE" and selected:
        _fail("REQUIRE_SINGLE attempt selection cannot contain selectedAttemptIds")
    return {"mode": mode, "selectedAttemptIds": dict(sorted(selected.items()))}


def _validate_uncertainty(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    settings = _mapping(value, "policy.uncertainty")
    _closed(settings, {"method", "samples", "confidence", "seed"}, "policy.uncertainty")
    if settings["method"] != "STRATIFIED_CLUSTER_BOOTSTRAP":
        _fail("policy.uncertainty.method must be STRATIFIED_CLUSTER_BOOTSTRAP")
    samples = settings["samples"]
    seed = settings["seed"]
    confidence = settings["confidence"]
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1000:
        _fail("policy.uncertainty.samples must be an integer of at least 1000")
    if isinstance(seed, bool) or not isinstance(seed, int):
        _fail("policy.uncertainty.seed must be an integer")
    if isinstance(confidence, bool) or not isinstance(confidence, int | float):
        _fail("policy.uncertainty.confidence must be numeric")
    if not math.isfinite(confidence) or not 0 < confidence < 1:
        _fail("policy.uncertainty.confidence must be between zero and one")
    return {
        "method": settings["method"],
        "samples": samples,
        "confidence": float(confidence),
        "seed": seed,
    }


def _validate_policy(value: object) -> dict[str, Any]:
    policy = copy.deepcopy(_mapping(value, "policy"))
    _closed(
        policy,
        {
            "schemaVersion",
            "policyId",
            "policyVersion",
            "attemptSelection",
            "expectedJudgeSpecIds",
            "uncertainty",
        },
        "policy",
    )
    if policy["schemaVersion"] != REPORT_POLICY_SCHEMA_VERSION:
        _fail(f"policy.schemaVersion must be {REPORT_POLICY_SCHEMA_VERSION}")
    _text(policy["policyId"], "policy.policyId")
    _text(policy["policyVersion"], "policy.policyVersion")
    selection = _validate_attempt_selection(policy["attemptSelection"])
    expected = _mapping(policy["expectedJudgeSpecIds"], "policy.expectedJudgeSpecIds")
    if not expected:
        _fail("policy.expectedJudgeSpecIds must not be empty")
    for dimension, spec_id in expected.items():
        if dimension not in {"fact_memory_consistency", "sequential_fit"}:
            _fail(f"policy.expectedJudgeSpecIds has unsupported dimension {dimension}")
        _text(spec_id, f"policy.expectedJudgeSpecIds.{dimension}")
    policy["attemptSelection"] = selection
    policy["expectedJudgeSpecIds"] = dict(sorted(expected.items()))
    policy["uncertainty"] = _validate_uncertainty(policy["uncertainty"])
    return policy


def _extract_judgment(value: object) -> object:
    if isinstance(value, dict) and "judgment" in value:
        return value["judgment"]
    return value


def _normalize_inputs(
    records: object, policy: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    envelope = _mapping(records, "records")
    _closed(envelope, {"frozenItems", "judgments"}, "records")
    items: list[dict[str, Any]] = []
    item_index: dict[str, dict[str, Any]] = {}
    for raw in _list(envelope["frozenItems"], "records.frozenItems"):
        try:
            item = validate_evaluation_item(raw)
        except EvaluationContractError as error:
            raise EvaluationReportError(str(error)) from error
        item_id = item["itemId"]
        if item_id in item_index:
            _fail(f"records.frozenItems contains duplicate itemId {item_id}")
        if item["dimension"] not in policy["expectedJudgeSpecIds"]:
            _fail(f"no expected Judge spec is declared for dimension {item['dimension']}")
        item_index[item_id] = item
        items.append(item)
    if not items:
        _fail("records.frozenItems must not be empty")

    attempts: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    attempt_digests: dict[tuple[str, str, str], str] = {}
    judgment_origins: set[str] = set()
    for raw in _list(envelope["judgments"], "records.judgments"):
        document = _extract_judgment(raw)
        if not isinstance(document, dict):
            _fail("each judgment record must be a judgment or T2 result envelope")
        item_id = document.get("itemId")
        if item_id not in item_index:
            _fail(f"judgment itemId {item_id} is outside the frozen item universe")
        try:
            judgment = validate_judgment(document, item_index[item_id])
        except EvaluationContractError as error:
            raise EvaluationReportError(str(error)) from error
        expected_spec = policy["expectedJudgeSpecIds"][judgment["dimension"]]
        if judgment["judgeSpecId"] != expected_spec:
            _fail(
                f"judgment Judge spec {judgment['judgeSpecId']} does not match the frozen policy"
            )
        identity = (item_id, judgment["judgeSpecId"], judgment["attemptId"])
        previous = attempt_digests.setdefault(identity, judgment["judgmentId"])
        if previous != judgment["judgmentId"]:
            _fail(f"conflicting duplicate attempt identity for item {item_id}")
        attempts[(item_id, judgment["judgeSpecId"])][judgment["attemptId"]] = judgment
        judgment_origins.add(judgment["origin"])

    selected: dict[str, dict[str, Any]] = {}
    explicit = policy["attemptSelection"]["selectedAttemptIds"]
    used_explicit: set[str] = set()
    for item in items:
        item_id = item["itemId"]
        spec_id = policy["expectedJudgeSpecIds"][item["dimension"]]
        candidates = attempts.get((item_id, spec_id), {})
        if not candidates:
            continue
        if len(candidates) == 1 and policy["attemptSelection"]["mode"] == "REQUIRE_SINGLE":
            selected[item_id] = next(iter(candidates.values()))
            continue
        attempt_id = explicit.get(item_id)
        if attempt_id is None:
            _fail(f"item {item_id} requires predeclared attempt selection")
        if attempt_id not in candidates:
            _fail(f"selected attempt {attempt_id} does not exist for item {item_id}")
        used_explicit.add(item_id)
        selected[item_id] = candidates[attempt_id]
    unused = sorted(set(explicit) - used_explicit - {key for key in selected if key in explicit})
    if unused:
        _fail(f"selectedAttemptIds contains unused item ids: {', '.join(unused)}")
    return sorted(items, key=lambda item: item["itemId"]), selected, sorted(judgment_origins)


def _scope_document(item: Mapping[str, Any], judge_spec_id: str) -> dict[str, Any]:
    return {
        "unit": item["unit"],
        "dimension": item["dimension"],
        "rubricVersion": item["rubricVersion"],
        "evidenceView": item["evidenceView"],
        "judgeSpecId": judge_spec_id,
        "productScope": copy.deepcopy(item["productScope"]),
        "split": copy.deepcopy(item["split"]),
    }


def _lineage(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    known_groups = {
        item["grouping"]["groupId"]
        for item in items
        if item["grouping"]["groupId"] is not None
    }
    strata = {
        item["split"]["samplingStratum"]
        for item in items
        if item["split"]["samplingStratum"] not in {None, "UNKNOWN"}
    }
    return {
        "knownIndependentFamilies": len(known_groups),
        "unknownLineageItems": sum(
            item["grouping"]["groupId"] is None for item in items
        ),
        "knownSamplingStrata": sorted(strata),
        "unknownSplitItems": sum(
            item["split"]["samplingStratum"] in {None, "UNKNOWN"} for item in items
        ),
    }


def _conversation_lengths(
    items: Sequence[dict[str, Any]],
) -> list[tuple[int | None, list[dict[str, Any]]]]:
    grouped: dict[int | None, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        grouped[item["grouping"]["conversationLengthTurns"]].append(item)
    return sorted(grouped.items(), key=lambda pair: (pair[0] is None, pair[0] or 0))


def _quality_length_breakdown(
    items: Sequence[dict[str, Any]], selected: Mapping[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for length, members in _conversation_lengths(items):
        counts = Counter()
        for item in members:
            counts["frozenItems"] += 1
            record = selected.get(item["itemId"])
            if record is None or record["status"] in {"ERROR", "PENDING"}:
                counts.update({"eligible": 1, "acceptabilityUnresolved": 1})
            elif record["status"] == "NOT_APPLICABLE":
                counts["notApplicable"] += 1
            elif record["acceptability"] == "ABSTAIN":
                counts.update({"eligible": 1, "acceptabilityUnresolved": 1})
            else:
                counts.update({"eligible": 1, "acceptabilityResolved": 1})
                if record["gradeStatus"] == "RESOLVED":
                    counts["gradeResolved"] += 1
                else:
                    counts["gradeUnresolvedAcceptable"] += 1
        rows.append(
            {
                "conversationLengthTurns": length,
                **{
                    key: counts[key]
                    for key in (
                        "frozenItems",
                        "eligible",
                        "acceptabilityResolved",
                        "acceptabilityUnresolved",
                        "gradeResolved",
                        "gradeUnresolvedAcceptable",
                        "notApplicable",
                    )
                },
            }
        )
    return rows


def _fact_length_breakdown(
    items: Sequence[dict[str, Any]], selected: Mapping[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for length, members in _conversation_lengths(items):
        counts = Counter()
        for item in members:
            counts["frozenItems"] += 1
            _count_factual_response_requirement(counts, item)
            record = selected.get(item["itemId"])
            if record is None or record["status"] in {"ERROR", "PENDING"}:
                counts.update({"eligible": 1, "decisionUnresolved": 1})
            elif record["status"] == "NOT_APPLICABLE":
                counts["notApplicable"] += 1
            elif record["verdict"] == "ABSTAIN":
                counts.update({"eligible": 1, "decisionUnresolved": 1})
            else:
                counts.update({"eligible": 1, "decisionResolved": 1})
        rows.append(
            {
                "conversationLengthTurns": length,
                **{
                    key: counts[key]
                    for key in (
                        "frozenItems",
                        "eligible",
                        "decisionResolved",
                        "decisionUnresolved",
                        "notApplicable",
                        "factualResponseRequired",
                        "factualResponseNotRequired",
                        "factualResponseRequirementUnknown",
                    )
                },
            }
        )
    return rows


def _descriptive_uncertainty(
    rows: Sequence[tuple[Mapping[str, Any], float]], settings: dict[str, Any] | None
) -> dict[str, Any]:
    assumptions = [
        "Resamples whole grouping.groupId clusters within split.samplingStratum.",
        "The estimand is a TURN-weighted mean over resolved outcomes.",
        "The interval is descriptive and is not an upper bound on unseen rare errors.",
    ]
    if settings is None:
        return {
            "status": "NOT_ESTIMATED",
            "method": None,
            "reasons": ["POLICY_NOT_PREDECLARED"],
            "assumptions": assumptions,
            "interval": None,
        }
    if not rows:
        return {
            "status": "NOT_ESTIMATED",
            "method": settings["method"],
            "reasons": ["NO_RESOLVED_OUTCOMES"],
            "assumptions": assumptions,
            "interval": None,
        }
    reasons: list[str] = []
    observations: list[ClusteredPairedValue] = []
    strata_groups: dict[str, set[str]] = defaultdict(set)
    for item, value in rows:
        group_id = item["grouping"]["groupId"]
        stratum = item["split"]["samplingStratum"]
        if group_id is None:
            reasons.append("UNKNOWN_LINEAGE")
            continue
        if stratum in {None, "UNKNOWN"}:
            reasons.append("UNKNOWN_SAMPLING_STRATUM")
            continue
        strata_groups[stratum].add(group_id)
        observations.append(
            ClusteredPairedValue(scenario_id=group_id, stratum=stratum, value=value)
        )
    if not observations:
        return {
            "status": "INSUFFICIENT",
            "method": settings["method"],
            "reasons": sorted(set(reasons)),
            "assumptions": assumptions,
            "interval": None,
        }
    observations.sort(key=lambda row: (row.stratum, row.scenario_id, row.value))
    if len({row.scenario_id for row in observations}) < 2:
        reasons.append("FEWER_THAN_TWO_INDEPENDENT_FAMILIES")
    if any(len(groups) < 2 for groups in strata_groups.values()):
        reasons.append("STRATUM_HAS_FEWER_THAN_TWO_FAMILIES")
    try:
        interval = stratified_cluster_bootstrap(
            observations,
            samples=settings["samples"],
            confidence=settings["confidence"],
            seed=settings["seed"],
        )
    except PairedStatisticsError as error:
        reasons.append(f"BOOTSTRAP_INVALID:{error}")
        return {
            "status": "INSUFFICIENT",
            "method": settings["method"],
            "reasons": sorted(set(reasons)),
            "assumptions": assumptions,
            "interval": None,
        }
    if interval.lower == interval.upper:
        reasons.append("DEGENERATE_INTERVAL")
    return {
        "status": "INSUFFICIENT" if reasons else "DESCRIPTIVE",
        "method": settings["method"],
        "reasons": sorted(set(reasons)),
        "assumptions": assumptions,
        "interval": {
            "point": interval.point,
            "lower": interval.lower,
            "upper": interval.upper,
            "confidence": interval.confidence,
            "samples": interval.samples,
            "clusterCount": interval.cluster_count,
            "observationCount": interval.observation_count,
        },
    }


def _quality_scope(
    scope: dict[str, Any],
    items: Sequence[dict[str, Any]],
    selected: Mapping[str, dict[str, Any]],
    uncertainty: dict[str, Any] | None,
) -> dict[str, Any]:
    counts = Counter()
    grades: list[int] = []
    interval_rows: list[tuple[Mapping[str, Any], float]] = []
    outcomes: list[dict[str, Any]] = []
    for item in items:
        counts["frozenItems"] += 1
        record = selected.get(item["itemId"])
        if record is None:
            counts.update({"eligible": 1, "acceptabilityUnresolved": 1, "pending": 1})
            outcomes.append({"itemId": item["itemId"], "status": "MISSING_PENDING"})
            continue
        status = record["status"]
        if status == "NOT_APPLICABLE":
            counts["notApplicable"] += 1
        elif status in {"ERROR", "PENDING"}:
            counts.update(
                {
                    "eligible": 1,
                    "acceptabilityUnresolved": 1,
                    status.lower(): 1,
                }
            )
        elif record["acceptability"] == "ABSTAIN":
            counts.update({"eligible": 1, "acceptabilityUnresolved": 1, "abstain": 1})
        else:
            label = record["acceptability"].lower()
            counts.update({"eligible": 1, "acceptabilityResolved": 1, label: 1})
            interval_rows.append((item, 1.0 if label == "bad" else 0.0))
            if record["gradeStatus"] == "RESOLVED":
                counts["gradeResolved"] += 1
                grades.append(int(record["score"]))
            else:
                counts["gradeUnresolvedAcceptable"] += 1
        outcomes.append(
            {
                "itemId": item["itemId"],
                "status": status,
                "attemptId": record["attemptId"],
                "judgmentId": record["judgmentId"],
            }
        )
    ordered = {
        key: counts[key]
        for key in (
            "frozenItems",
            "eligible",
            "acceptabilityResolved",
            "bad",
            "acceptable",
            "acceptabilityUnresolved",
            "gradeResolved",
            "gradeUnresolvedAcceptable",
            "pending",
            "error",
            "abstain",
            "notApplicable",
        )
    }
    resolved = ordered["acceptabilityResolved"]
    eligible = ordered["eligible"]
    unresolved = ordered["acceptabilityUnresolved"]
    return {
        "scope": scope,
        "dataOrigins": {
            "items": sorted({item["origin"] for item in items}),
            "judgments": sorted(
                {
                    selected[item["itemId"]]["origin"]
                    for item in items
                    if item["itemId"] in selected
                }
            ),
        },
        "counts": ordered,
        "metrics": {
            "observedBadRate": _rate(ordered["bad"], resolved),
            "missingLabelSensitivity": (
                [ordered["bad"] / eligible, (ordered["bad"] + unresolved) / eligible]
                if eligible
                else None
            ),
            "meanGrade": sum(grades) / len(grades) if grades else None,
            "goodRate": _rate(sum(grade == 3 for grade in grades), len(grades)),
            "gradeCoverage": _rate(ordered["gradeResolved"], resolved),
        },
        "lineage": _lineage(items),
        "denominatorsByConversationLength": _quality_length_breakdown(items, selected),
        "uncertainty": _descriptive_uncertainty(interval_rows, uncertainty),
        "outcomes": sorted(outcomes, key=lambda row: row["itemId"]),
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
    }


def _fact_scope(
    scope: dict[str, Any],
    items: Sequence[dict[str, Any]],
    selected: Mapping[str, dict[str, Any]],
    uncertainty: dict[str, Any] | None,
) -> dict[str, Any]:
    counts = Counter()
    interval_rows: list[tuple[Mapping[str, Any], float]] = []
    outcomes: list[dict[str, Any]] = []
    for item in items:
        counts["frozenItems"] += 1
        _count_factual_response_requirement(counts, item)
        record = selected.get(item["itemId"])
        if record is None:
            counts.update({"eligible": 1, "decisionUnresolved": 1, "pending": 1})
            outcomes.append({"itemId": item["itemId"], "status": "MISSING_PENDING"})
            continue
        status = record["status"]
        if status == "NOT_APPLICABLE":
            counts["notApplicable"] += 1
        elif status in {"ERROR", "PENDING"}:
            counts.update(
                {"eligible": 1, "decisionUnresolved": 1, status.lower(): 1}
            )
        elif record["verdict"] == "ABSTAIN":
            counts.update({"eligible": 1, "decisionUnresolved": 1, "abstain": 1})
        else:
            verdict = record["verdict"].lower()
            counts.update({"eligible": 1, "decisionResolved": 1, verdict: 1})
            interval_rows.append((item, 1.0 if verdict == "fail" else 0.0))
        outcomes.append(
            {
                "itemId": item["itemId"],
                "status": status,
                "attemptId": record["attemptId"],
                "judgmentId": record["judgmentId"],
            }
        )
    ordered = {
        key: counts[key]
        for key in (
            "frozenItems",
            "eligible",
            "decisionResolved",
            "pass",
            "fail",
            "decisionUnresolved",
            "pending",
            "error",
            "abstain",
            "notApplicable",
            "factualResponseRequired",
            "factualResponseNotRequired",
            "factualResponseRequirementUnknown",
        )
    }
    eligible = ordered["eligible"]
    resolved = ordered["decisionResolved"]
    unresolved = ordered["decisionUnresolved"]
    return {
        "scope": scope,
        "dataOrigins": {
            "items": sorted({item["origin"] for item in items}),
            "judgments": sorted(
                {
                    selected[item["itemId"]]["origin"]
                    for item in items
                    if item["itemId"] in selected
                }
            ),
        },
        "counts": ordered,
        "metrics": {
            "observedFailureRate": _rate(ordered["fail"], resolved),
            "observedNotApplicableRate": _rate(
                ordered["notApplicable"], ordered["frozenItems"]
            ),
            "missingLabelSensitivity": (
                [ordered["fail"] / eligible, (ordered["fail"] + unresolved) / eligible]
                if eligible
                else None
            ),
        },
        "lineage": _lineage(items),
        "denominatorsByConversationLength": _fact_length_breakdown(items, selected),
        "uncertainty": _descriptive_uncertainty(interval_rows, uncertainty),
        "outcomes": sorted(outcomes, key=lambda row: row["itemId"]),
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
    }


def build_evaluation_report(records: object, policy: object) -> dict[str, object]:
    """Build a JSON-compatible report without dropping missing frozen outcomes."""

    normalized_policy = _validate_policy(policy)
    items, selected, judgment_origins = _normalize_inputs(records, normalized_policy)
    grouped: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    for item in items:
        scope = _scope_document(
            item, normalized_policy["expectedJudgeSpecIds"][item["dimension"]]
        )
        key = _canonical(scope)
        grouped.setdefault(key, (scope, []))[1].append(item)
    scopes: list[dict[str, Any]] = []
    for key in sorted(grouped):
        scope, scope_items = grouped[key]
        scope["itemIds"] = sorted(item["itemId"] for item in scope_items)
        scope["snapshotIds"] = sorted(
            {item["snapshot"]["snapshotId"] for item in scope_items}
        )
        if scope["dimension"] == "sequential_fit":
            scopes.append(
                _quality_scope(scope, scope_items, selected, normalized_policy["uncertainty"])
            )
        else:
            scopes.append(
                _fact_scope(scope, scope_items, selected, normalized_policy["uncertainty"])
            )
    selected_attempts = [
        {
            "itemId": item_id,
            "judgeSpecId": record["judgeSpecId"],
            "attemptId": record["attemptId"],
            "judgmentId": record["judgmentId"],
        }
        for item_id, record in sorted(selected.items())
    ]
    return {
        "schemaVersion": EVALUATION_REPORT_SCHEMA_VERSION,
        "policy": {
            "policyId": normalized_policy["policyId"],
            "policyVersion": normalized_policy["policyVersion"],
            "attemptSelection": normalized_policy["attemptSelection"],
            "uncertainty": normalized_policy["uncertainty"],
        },
        "executionStatus": "COMPLETED",
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
        "qualityDecisionReasons": ["CALIBRATION_EVIDENCE_NOT_PROVIDED"],
        "productApproval": "NOT_EVALUATED",
        "evaluatedDimensions": sorted({item["dimension"] for item in items}),
        "dataOrigins": {
            "items": sorted({item["origin"] for item in items}),
            "judgments": judgment_origins,
        },
        "selectedAttempts": selected_attempts,
        "scopes": scopes,
    }


__all__ = [
    "EVALUATION_REPORT_SCHEMA_VERSION",
    "REPORT_POLICY_SCHEMA_VERSION",
    "EvaluationReportError",
    "build_evaluation_report",
]

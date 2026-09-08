"""Offline HUMAN-versus-Judge calibration for frozen TURN evaluation items."""

from __future__ import annotations

import copy
import json
import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Never

from relationship_quest_eval.evaluation_contract import (
    EvaluationContractError,
    canonical_sha256,
    validate_evaluation_item,
    validate_judgment,
)
from relationship_quest_eval.evaluation_report import (
    _descriptive_uncertainty,
    _validate_attempt_selection,
    _validate_uncertainty,
)
from relationship_quest_eval.judge_adapter import JudgeAdapterError, JudgeSpec
from relationship_quest_eval.product_response_view import (
    ProductResponseViewError,
    build_product_response_snapshot,
    validate_product_response_evidence,
)

CALIBRATION_POLICY_SCHEMA_VERSION = "rqc-judge-calibration-policy-v1"
JUDGE_CALIBRATION_SCHEMA_VERSION = "rqc-judge-calibration-v1"


class JudgeCalibrationError(ValueError):
    """Raised when a calibration input cannot preserve its frozen provenance."""


def _fail(message: str) -> Never:
    raise JudgeCalibrationError(message)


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


def _timestamp(value: object, path: str) -> datetime:
    text = _text(value, path)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise JudgeCalibrationError(f"{path} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None:
        _fail(f"{path} must include a timezone")
    return parsed


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _factual_response_requirement_key(item: Mapping[str, Any]) -> str:
    required = item.get("factualResponseRequired")
    if required is True:
        return "factualResponseRequired"
    if required is False:
        return "factualResponseNotRequired"
    return "factualResponseRequirementUnknown"


def _validate_trusted_inventory(value: object) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen_judgments: set[str] = set()
    seen_sources: set[tuple[str, str, str]] = set()
    keys = {
        "judgmentId",
        "sourceSystem",
        "sourceRecordId",
        "sourceRevision",
        "itemId",
        "snapshotId",
        "rubricVersion",
        "recordRole",
    }
    for index, raw in enumerate(_list(value, "policy.trustedHumanRecords")):
        path = f"policy.trustedHumanRecords[{index}]"
        entry = copy.deepcopy(_mapping(raw, path))
        _closed(entry, keys, path)
        for field in keys - {"recordRole"}:
            _text(entry[field], f"{path}.{field}")
        if entry["recordRole"] not in {"INDEPENDENT", "ADJUDICATION"}:
            _fail(f"{path}.recordRole must be INDEPENDENT or ADJUDICATION")
        if entry["judgmentId"] in seen_judgments:
            _fail(f"{path}.judgmentId is duplicated")
        source_key = (
            entry["sourceSystem"],
            entry["sourceRecordId"],
            entry["sourceRevision"],
        )
        if source_key in seen_sources:
            _fail(f"{path} duplicates a trusted source revision")
        seen_judgments.add(entry["judgmentId"])
        seen_sources.add(source_key)
        entries.append(entry)
    return sorted(entries, key=lambda entry: entry["judgmentId"])


def _validate_metric_limits(value: object) -> dict[str, dict[str, object]]:
    raw_limits = _mapping(value, "policy.qualification.metricLimits")
    if not raw_limits:
        _fail("policy.qualification.metricLimits must not be empty")
    allowed = {
        "badFalseNegativeRate",
        "badFalsePositiveRate",
        "badJudgeCoverage",
        "ordinalDisagreementRate",
        "ordinalJudgeCoverage",
        "factFalseNegativeRate",
        "factFalsePositiveRate",
        "factJudgeCoverage",
    }
    limits: dict[str, dict[str, object]] = {}
    for metric, raw in raw_limits.items():
        if metric not in allowed:
            _fail(f"policy.qualification.metricLimits has unsupported metric {metric}")
        limit = _mapping(raw, f"policy.qualification.metricLimits.{metric}")
        _closed(limit, {"direction", "value"}, f"policy.qualification.metricLimits.{metric}")
        if limit["direction"] not in {"MAXIMUM", "MINIMUM"}:
            _fail(f"metric limit {metric} direction must be MAXIMUM or MINIMUM")
        number = limit["value"]
        if isinstance(number, bool) or not isinstance(number, int | float):
            _fail(f"metric limit {metric} value must be numeric")
        if not math.isfinite(number) or not 0 <= number <= 1:
            _fail(f"metric limit {metric} value must be between zero and one")
        limits[metric] = {"direction": limit["direction"], "value": float(number)}
    return dict(sorted(limits.items()))


def _validate_family_split_manifest(value: object) -> dict[str, Any]:
    manifest = copy.deepcopy(
        _mapping(value, "policy.qualification.familySplitManifest")
    )
    keys = {
        "manifestId",
        "manifestVersion",
        "sourceSystem",
        "sourceRecordId",
        "sourceRevision",
        "developmentFamilyIds",
        "holdoutFamilyIds",
        "holdoutItemIds",
        "manifestSha256",
    }
    _closed(manifest, keys, "policy.qualification.familySplitManifest")
    for field in keys - {
        "developmentFamilyIds",
        "holdoutFamilyIds",
        "holdoutItemIds",
    }:
        _text(manifest[field], f"policy.qualification.familySplitManifest.{field}")
    for field in ("developmentFamilyIds", "holdoutFamilyIds", "holdoutItemIds"):
        values = _list(
            manifest[field], f"policy.qualification.familySplitManifest.{field}"
        )
        if not values:
            _fail(f"policy.qualification.familySplitManifest.{field} must not be empty")
        for index, item in enumerate(values):
            _text(
                item,
                f"policy.qualification.familySplitManifest.{field}[{index}]",
            )
        if len(values) != len(set(values)):
            _fail(f"policy.qualification.familySplitManifest.{field} has duplicates")
        manifest[field] = sorted(values)
    if set(manifest["developmentFamilyIds"]) & set(manifest["holdoutFamilyIds"]):
        _fail("family split manifest development and holdout families must be disjoint")
    content = {key: value for key, value in manifest.items() if key != "manifestSha256"}
    if manifest["manifestSha256"] != canonical_sha256(content):
        _fail("policy.qualification.familySplitManifest.manifestSha256 is invalid")
    return manifest


def _validate_qualification(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    qualification = copy.deepcopy(_mapping(value, "policy.qualification"))
    _closed(
        qualification,
        {
            "useCase",
            "evaluationPopulation",
            "familySplitManifest",
            "heldOutSplit",
            "minimumIndependentFamilies",
            "metricLimits",
            "uncertainty",
        },
        "policy.qualification",
    )
    if qualification["useCase"] not in {
        "REVIEW_TRIAGE",
        "OPERATING_QUALITY_ESTIMATION",
        "CANDIDATE_ADOPTION",
    }:
        _fail("policy.qualification.useCase is unsupported")
    population = _mapping(
        qualification["evaluationPopulation"],
        "policy.qualification.evaluationPopulation",
    )
    population_keys = {
        "populationId",
        "populationVersion",
        "purpose",
        "sourceSystem",
        "sourceRecordId",
        "sourceRevision",
        "itemIdsSha256",
    }
    _closed(population, population_keys, "policy.qualification.evaluationPopulation")
    for field in population_keys - {"purpose"}:
        _text(population[field], f"policy.qualification.evaluationPopulation.{field}")
    if population["purpose"] != "EMPIRICAL_CALIBRATION":
        _fail(
            "policy.qualification.evaluationPopulation.purpose must be "
            "EMPIRICAL_CALIBRATION"
        )
    qualification["familySplitManifest"] = _validate_family_split_manifest(
        qualification["familySplitManifest"]
    )
    split = _mapping(qualification["heldOutSplit"], "policy.qualification.heldOutSplit")
    split_keys = {
        "name",
        "assignmentVersion",
        "samplingPolicyId",
        "samplingPolicyVersion",
    }
    _closed(split, split_keys, "policy.qualification.heldOutSplit")
    for field in split_keys:
        _text(split[field], f"policy.qualification.heldOutSplit.{field}")
    minimum = qualification["minimumIndependentFamilies"]
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 1:
        _fail("policy.qualification.minimumIndependentFamilies must be positive")
    qualification["metricLimits"] = _validate_metric_limits(qualification["metricLimits"])
    try:
        qualification["uncertainty"] = _validate_uncertainty(qualification["uncertainty"])
    except ValueError as error:
        raise JudgeCalibrationError(str(error)) from error
    if qualification["uncertainty"] is None:
        _fail("policy.qualification.uncertainty must be predeclared")
    return qualification


def _validate_policy_approval(
    value: object, qualification: dict[str, Any] | None
) -> dict[str, Any] | None:
    if value is None:
        return None
    if qualification is None:
        _fail("policy.policyApproval requires a qualification policy")
    approval = copy.deepcopy(_mapping(value, "policy.policyApproval"))
    _closed(
        approval,
        {
            "sourceSystem",
            "sourceRecordId",
            "sourceRevision",
            "approvedBy",
            "approvedAt",
            "qualificationSha256",
        },
        "policy.policyApproval",
    )
    for field in (
        "sourceSystem",
        "sourceRecordId",
        "sourceRevision",
        "approvedBy",
        "qualificationSha256",
    ):
        _text(approval[field], f"policy.policyApproval.{field}")
    _timestamp(approval["approvedAt"], "policy.policyApproval.approvedAt")
    expected = canonical_sha256(qualification)
    if approval["qualificationSha256"] != expected:
        _fail("policy.policyApproval does not bind the qualification content")
    return approval


def _validate_policy(value: object) -> dict[str, Any]:
    policy = copy.deepcopy(_mapping(value, "policy"))
    _closed(
        policy,
        {
            "schemaVersion",
            "policyId",
            "policyVersion",
            "attemptSelection",
            "humanResolution",
            "trustedHumanRecords",
            "judgeSpecs",
            "stabilityDiagnostics",
            "qualification",
            "policyApproval",
        },
        "policy",
    )
    if policy["schemaVersion"] != CALIBRATION_POLICY_SCHEMA_VERSION:
        _fail(f"policy.schemaVersion must be {CALIBRATION_POLICY_SCHEMA_VERSION}")
    _text(policy["policyId"], "policy.policyId")
    _text(policy["policyVersion"], "policy.policyVersion")
    if policy["humanResolution"] != "UNANIMOUS_OR_ADJUDICATED":
        _fail("policy.humanResolution must be UNANIMOUS_OR_ADJUDICATED")
    try:
        policy["attemptSelection"] = _validate_attempt_selection(policy["attemptSelection"])
    except ValueError as error:
        raise JudgeCalibrationError(str(error)) from error
    policy["trustedHumanRecords"] = _validate_trusted_inventory(
        policy["trustedHumanRecords"]
    )
    specs: list[dict[str, object]] = []
    seen_specs: set[str] = set()
    for raw in _list(policy["judgeSpecs"], "policy.judgeSpecs"):
        try:
            spec = JudgeSpec.from_dict(raw)
        except JudgeAdapterError as error:
            raise JudgeCalibrationError(f"invalid frozen JudgeSpec: {error}") from error
        if spec.judge_spec_id in seen_specs:
            _fail(f"policy.judgeSpecs duplicates {spec.judge_spec_id}")
        seen_specs.add(spec.judge_spec_id)
        specs.append(spec.as_dict())
    policy["judgeSpecs"] = sorted(specs, key=lambda spec: str(spec["judgeSpecId"]))
    policy["stabilityDiagnostics"] = copy.deepcopy(
        _list(policy["stabilityDiagnostics"], "policy.stabilityDiagnostics")
    )
    policy["qualification"] = _validate_qualification(policy["qualification"])
    policy["policyApproval"] = _validate_policy_approval(
        policy["policyApproval"], policy["qualification"]
    )
    return policy


def _normalize_items(value: object) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for raw in _list(value, "frozen_items"):
        try:
            item = validate_evaluation_item(raw)
        except EvaluationContractError as error:
            raise JudgeCalibrationError(str(error)) from error
        if item["itemId"] in index:
            _fail(f"frozen_items contains duplicate itemId {item['itemId']}")
        index[item["itemId"]] = item
        items.append(item)
    if not items:
        _fail("frozen_items must not be empty")
    return sorted(items, key=lambda item: item["itemId"]), index


def _extract_judgment(value: object) -> object:
    if isinstance(value, dict) and "judgment" in value:
        return value["judgment"]
    return value


def _validated_records(
    values: object,
    item_index: Mapping[str, dict[str, Any]],
    path: str,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    attempts: dict[tuple[str, str, str], str] = {}
    for raw in _list(values, path):
        document = _extract_judgment(raw)
        if not isinstance(document, dict):
            _fail(f"{path} entries must be judgments or T2 result envelopes")
        item_id = document.get("itemId")
        if item_id not in item_index:
            _fail(f"{path} itemId {item_id} is outside the frozen item universe")
        try:
            record = validate_judgment(document, item_index[item_id])
        except EvaluationContractError as error:
            raise JudgeCalibrationError(str(error)) from error
        identity = (record["itemId"], record["judgeSpecId"], record["attemptId"])
        previous = attempts.setdefault(identity, record["judgmentId"])
        if previous != record["judgmentId"]:
            _fail(f"{path} has conflicting duplicate attempt identity for item {item_id}")
        if previous == record["judgmentId"] and any(
            existing["judgmentId"] == record["judgmentId"] for existing in records
        ):
            continue
        records.append(record)
    return sorted(
        records,
        key=lambda row: (
            row["itemId"],
            row["judgeSpecId"],
            row["attemptId"],
            row["judgmentId"],
        ),
    )


def _trusted_human_records(
    records: Sequence[dict[str, Any]],
    inventory: Sequence[dict[str, Any]],
    item_index: Mapping[str, dict[str, Any]],
) -> tuple[
    list[tuple[dict[str, Any], dict[str, Any]]],
    list[dict[str, str]],
    set[str],
    list[dict[str, Any]],
]:
    by_judgment = {entry["judgmentId"]: entry for entry in inventory}
    trusted: list[tuple[dict[str, Any], dict[str, Any]]] = []
    exclusions: list[dict[str, str]] = []
    matched: set[str] = set()
    diagnostics: list[dict[str, Any]] = []
    for record in records:
        reason: str | None = None
        provenance = record["humanProvenance"]
        if record["origin"] != "HUMAN":
            reason = "HUMAN_ORIGIN_NOT_HUMAN"
        entry = by_judgment.get(record["judgmentId"])
        if reason is None and entry is None:
            reason = "HUMAN_RECORD_NOT_IN_TRUSTED_INVENTORY"
        if reason is None:
            assert provenance is not None and entry is not None
            expected = {
                "sourceSystem": provenance["sourceSystem"],
                "sourceRecordId": provenance["sourceRecordId"],
                "sourceRevision": provenance["sourceRevision"],
                "itemId": record["itemId"],
                "snapshotId": record["snapshotId"],
                "rubricVersion": record["rubricVersion"],
            }
            if any(entry[field] != value for field, value in expected.items()):
                reason = "TRUSTED_HUMAN_BINDING_MISMATCH"
            else:
                matched.add(record["judgmentId"])
        if (
            reason is None
            and provenance is not None
            and provenance["verificationStatus"] != "VERIFIED"
        ):
            reason = "HUMAN_PROVENANCE_NOT_VERIFIED"
        if reason is None:
            try:
                validate_product_response_evidence(
                    record,
                    build_product_response_snapshot(item_index[record["itemId"]]),
                )
            except ProductResponseViewError:
                reason = "HUMAN_EVIDENCE_OUTSIDE_PRODUCT_RESPONSE_VIEW"
        if reason is None:
            assert entry is not None
            trusted.append((record, entry))
        else:
            exclusions.append(
                {
                    "judgmentId": record["judgmentId"],
                    "itemId": record["itemId"],
                    "reason": reason,
                }
            )
        diagnostics.append(
            {
                "judgmentId": record["judgmentId"],
                "itemId": record["itemId"],
                "reviewerRef": provenance["reviewerRef"] if provenance else None,
                "verificationStatus": (
                    provenance["verificationStatus"] if provenance else None
                ),
                "sourceSystem": provenance["sourceSystem"] if provenance else None,
                "sourceRecordId": provenance["sourceRecordId"] if provenance else None,
                "sourceRevision": provenance["sourceRevision"] if provenance else None,
                "eligibility": "TRUSTED" if reason is None else "EXCLUDED",
                "reason": reason,
            }
        )
    return (
        trusted,
        sorted(exclusions, key=lambda row: row["judgmentId"]),
        matched,
        sorted(diagnostics, key=lambda row: row["judgmentId"]),
    )


def _quality_signature(record: Mapping[str, Any]) -> tuple[object, ...]:
    if record["status"] != "COMPLETED":
        return (record["status"],)
    return (record["status"], record["acceptability"], record["gradeStatus"], record["score"])


def _fact_signature(record: Mapping[str, Any]) -> tuple[object, ...]:
    if record["status"] != "COMPLETED":
        return (record["status"],)
    return (record["status"], record["verdict"])


def _resolve_human_item(
    rows: Sequence[tuple[dict[str, Any], dict[str, Any]]], dimension: str
) -> tuple[dict[str, Any], int, int, bool]:
    if not rows:
        return {"decision": None, "grade": None}, 0, 0, False
    adjudications = [row for row, entry in rows if entry["recordRole"] == "ADJUDICATION"]
    signature = _quality_signature if dimension == "sequential_fit" else _fact_signature
    if adjudications:
        unique = {signature(row) for row in adjudications}
        if len(unique) != 1:
            return (
                {"decision": None, "grade": None},
                len({row["humanProvenance"]["reviewerRef"] for row in adjudications}),
                max(0, len(adjudications) - 1),
                True,
            )
        selected = min(adjudications, key=lambda row: row["judgmentId"])
        voter_count = len({row["humanProvenance"]["reviewerRef"] for row in adjudications})
        return _resolved_value(selected, dimension), voter_count, 0, False

    by_reviewer: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row, entry in rows:
        if entry["recordRole"] == "INDEPENDENT":
            by_reviewer[row["humanProvenance"]["reviewerRef"]].append(row)
    votes: list[dict[str, Any]] = []
    duplicate_revisions = 0
    conflicting_history = False
    for reviewer in sorted(by_reviewer):
        reviewer_rows = by_reviewer[reviewer]
        duplicate_revisions += max(0, len(reviewer_rows) - 1)
        if len({signature(row) for row in reviewer_rows}) != 1:
            conflicting_history = True
            continue
        votes.append(min(reviewer_rows, key=lambda row: row["judgmentId"]))
    if conflicting_history:
        return (
            {"decision": None, "grade": None},
            len(by_reviewer),
            duplicate_revisions,
            True,
        )
    if not votes:
        return (
            {"decision": None, "grade": None},
            len(by_reviewer),
            duplicate_revisions,
            False,
        )
    resolved = [_resolved_value(row, dimension) for row in votes]
    decisions = {value["decision"] for value in resolved}
    if len(decisions) != 1 or None in decisions:
        return (
            {"decision": None, "grade": None},
            len(by_reviewer),
            duplicate_revisions,
            False,
        )
    decision = next(iter(decisions))
    if dimension == "sequential_fit" and decision == "ACCEPTABLE":
        grades = {value["grade"] for value in resolved}
        grade = next(iter(grades)) if len(grades) == 1 and None not in grades else None
        return (
            {"decision": decision, "grade": grade},
            len(by_reviewer),
            duplicate_revisions,
            False,
        )
    grade = resolved[0]["grade"] if dimension == "sequential_fit" else None
    return (
        {"decision": decision, "grade": grade},
        len(by_reviewer),
        duplicate_revisions,
        False,
    )


def _resolved_value(record: Mapping[str, Any], dimension: str) -> dict[str, Any]:
    if record["status"] != "COMPLETED":
        return {"decision": None, "grade": None}
    if dimension == "sequential_fit":
        decision = record["acceptability"]
        if decision == "ABSTAIN":
            return {"decision": None, "grade": None}
        grade = int(record["score"]) if record["gradeStatus"] == "RESOLVED" else None
        return {"decision": decision, "grade": grade}
    decision = record["verdict"]
    return {
        "decision": decision if decision in {"PASS", "FAIL"} else None,
        "grade": None,
    }


def _select_judge_attempts(
    records: Sequence[dict[str, Any]], selection: Mapping[str, Any]
) -> dict[tuple[str, str], dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in records:
        grouped[(row["itemId"], row["judgeSpecId"])][row["attemptId"]] = row
    selected: dict[tuple[str, str], dict[str, Any]] = {}
    explicit = selection["selectedAttemptIds"]
    used: set[str] = set()
    for identity in sorted(grouped):
        item_id, _ = identity
        candidates = grouped[identity]
        if len(candidates) == 1 and selection["mode"] == "REQUIRE_SINGLE":
            selected[identity] = next(iter(candidates.values()))
            continue
        attempt_id = explicit.get(item_id)
        if attempt_id is None:
            _fail(f"item {item_id} requires predeclared attempt selection")
        if attempt_id not in candidates:
            _fail(f"selected attempt {attempt_id} does not exist for item {item_id}")
        used.add(item_id)
        selected[identity] = candidates[attempt_id]
    unused = sorted(set(explicit) - used - {item for item, _ in selected})
    if unused:
        _fail(f"selectedAttemptIds contains unused item ids: {', '.join(unused)}")
    return selected


def _validate_stability(
    values: Sequence[object],
    item_index: Mapping[str, dict[str, Any]],
    calibrated_scopes: set[tuple[str, str]],
) -> dict[str, Any]:
    seen: set[str] = set()
    disagreements: list[str] = []
    not_run = 0
    keys = {
        "diagnosticId",
        "kind",
        "status",
        "itemRefs",
        "judgeSpecId",
        "unit",
        "dimension",
        "rubricVersion",
        "evidenceView",
    }
    for index, raw in enumerate(values):
        path = f"policy.stabilityDiagnostics[{index}]"
        diagnostic = _mapping(raw, path)
        _closed(diagnostic, keys, path)
        diagnostic_id = _text(diagnostic["diagnosticId"], f"{path}.diagnosticId")
        if diagnostic_id in seen:
            _fail(f"{path}.diagnosticId is duplicated")
        seen.add(diagnostic_id)
        if diagnostic["kind"] not in {"AB_ORDER_REVERSAL", "SEMANTIC_STABILITY"}:
            _fail(f"{path}.kind is unsupported")
        if diagnostic["status"] not in {"CONSISTENT", "DISAGREEMENT", "NOT_RUN"}:
            _fail(f"{path}.status is unsupported")
        item_refs = _list(diagnostic["itemRefs"], f"{path}.itemRefs")
        if not item_refs:
            _fail(f"{path}.itemRefs must not be empty")
        for item_id in item_refs:
            if item_id not in item_index:
                _fail(f"{path}.itemRefs contains an out-of-universe item")
            item = item_index[item_id]
            for field, item_field in (
                ("unit", "unit"),
                ("dimension", "dimension"),
                ("rubricVersion", "rubricVersion"),
                ("evidenceView", "evidenceView"),
            ):
                if diagnostic[field] != item[item_field]:
                    _fail(f"{path}.{field} does not match its frozen item context")
        judge_spec_id = _text(diagnostic["judgeSpecId"], f"{path}.judgeSpecId")
        if (diagnostic["dimension"], judge_spec_id) not in calibrated_scopes:
            _fail(f"{path}.judgeSpecId does not identify a calibrated Judge spec")
        if diagnostic["status"] == "DISAGREEMENT":
            disagreements.append(diagnostic_id)
        elif diagnostic["status"] == "NOT_RUN":
            not_run += 1
    return {
        "diagnosticCount": len(seen),
        "disagreementCount": len(disagreements),
        "notRunCount": not_run,
        "disagreementDiagnosticRefs": sorted(disagreements),
    }


def _quality_calibration_scope(
    items: Sequence[dict[str, Any]],
    human: Mapping[str, dict[str, Any]],
    reviewer_counts: Mapping[str, tuple[int, int, int, bool]],
    judge: Mapping[tuple[str, str | None], dict[str, Any]],
    judge_spec_id: str | None,
    uncertainty: dict[str, Any] | None,
) -> dict[str, Any]:
    confusion = Counter()
    ordinal = {
        str(human_grade): {str(judge_grade): 0 for judge_grade in (1, 2, 3)}
        for human_grade in (1, 2, 3)
    }
    false_negatives: list[str] = []
    false_positives: list[str] = []
    human_resolved = comparable = ordinal_human = ordinal_comparable = 0
    partial_grade = unique_reviewers = duplicate_revisions = 0
    fn_rows: list[tuple[Mapping[str, Any], float]] = []
    fp_rows: list[tuple[Mapping[str, Any], float]] = []
    ordinal_rows: list[tuple[Mapping[str, Any], float]] = []
    for item in items:
        item_id = item["itemId"]
        truth = human.get(item_id, {"decision": None, "grade": None})
        reviewer_count, duplicate_count, _, _ = reviewer_counts.get(
            item_id, (0, 0, 0, False)
        )
        unique_reviewers += reviewer_count
        duplicate_revisions += duplicate_count
        if truth["decision"] == "ACCEPTABLE" and truth["grade"] is None:
            partial_grade += 1
        if truth["decision"] in {"BAD", "ACCEPTABLE"}:
            human_resolved += 1
        if truth["grade"] in {1, 2, 3}:
            ordinal_human += 1
        prediction_record = judge.get((item_id, judge_spec_id))
        prediction = (
            _resolved_value(prediction_record, "sequential_fit")
            if prediction_record is not None
            else {"decision": None, "grade": None}
        )
        if truth["decision"] in {"BAD", "ACCEPTABLE"} and prediction["decision"] in {
            "BAD",
            "ACCEPTABLE",
        }:
            comparable += 1
            confusion[(truth["decision"], prediction["decision"])] += 1
            if truth["decision"] == "BAD":
                missed = prediction["decision"] == "ACCEPTABLE"
                fn_rows.append((item, float(missed)))
                if missed:
                    false_negatives.append(item_id)
            else:
                false_alarm = prediction["decision"] == "BAD"
                fp_rows.append((item, float(false_alarm)))
                if false_alarm:
                    false_positives.append(item_id)
        if truth["grade"] in {1, 2, 3} and prediction["grade"] in {1, 2, 3}:
            ordinal_comparable += 1
            ordinal[str(truth["grade"])][str(prediction["grade"])] += 1
            ordinal_rows.append((item, float(truth["grade"] != prediction["grade"])))
    tp = confusion[("BAD", "BAD")]
    fn = confusion[("BAD", "ACCEPTABLE")]
    fp = confusion[("ACCEPTABLE", "BAD")]
    tn = confusion[("ACCEPTABLE", "ACCEPTABLE")]
    length_rows: list[dict[str, Any]] = []
    length_groups: dict[int | None, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        length_groups[item["grouping"]["conversationLengthTurns"]].append(item)
    for length, members in sorted(
        length_groups.items(), key=lambda pair: (pair[0] is None, pair[0] or 0)
    ):
        denominators = Counter()
        for item in members:
            truth = human.get(item["itemId"], {"decision": None, "grade": None})
            prediction_record = judge.get((item["itemId"], judge_spec_id))
            prediction = (
                _resolved_value(prediction_record, "sequential_fit")
                if prediction_record is not None
                else {"decision": None, "grade": None}
            )
            denominators["frozenItems"] += 1
            if truth["decision"] in {"BAD", "ACCEPTABLE"}:
                denominators["humanAcceptabilityResolved"] += 1
                if prediction["decision"] in {"BAD", "ACCEPTABLE"}:
                    denominators["badComparablePairs"] += 1
            if truth["grade"] in {1, 2, 3}:
                denominators["humanGradeResolved"] += 1
                if prediction["grade"] in {1, 2, 3}:
                    denominators["ordinalComparablePairs"] += 1
        length_rows.append(
            {
                "conversationLengthTurns": length,
                **{
                    field: denominators[field]
                    for field in (
                        "frozenItems",
                        "humanAcceptabilityResolved",
                        "badComparablePairs",
                        "humanGradeResolved",
                        "ordinalComparablePairs",
                    )
                },
            }
        )
    return {
        "badDetection": {
            "confusion": {
                "humanBAD_judgeBAD": tp,
                "humanBAD_judgeACCEPTABLE": fn,
                "humanACCEPTABLE_judgeBAD": fp,
                "humanACCEPTABLE_judgeACCEPTABLE": tn,
            },
            "humanResolved": human_resolved,
            "comparablePairs": comparable,
            "judgeCoverage": _rate(comparable, human_resolved),
            "precision": _rate(tp, tp + fp),
            "recall": _rate(tp, tp + fn),
            "falseNegativeRate": _rate(fn, tp + fn),
            "falsePositiveRate": _rate(fp, fp + tn),
            "falseNegativeItemRefs": sorted(false_negatives),
            "falsePositiveItemRefs": sorted(false_positives),
            "uncertainty": {
                "falseNegativeRate": _descriptive_uncertainty(fn_rows, uncertainty),
                "falsePositiveRate": _descriptive_uncertainty(fp_rows, uncertainty),
            },
        },
        "ordinalGrades": {
            "confusion": ordinal,
            "humanResolved": ordinal_human,
            "comparablePairs": ordinal_comparable,
            "judgeCoverage": _rate(ordinal_comparable, ordinal_human),
            "disagreementRate": _rate(
                sum(value for h, row in ordinal.items() for j, value in row.items() if h != j),
                ordinal_comparable,
            ),
            "uncertainty": {
                "disagreementRate": _descriptive_uncertainty(ordinal_rows, uncertainty)
            },
        },
        "humanResolution": {
            "rawTrustedLabelCount": sum(
                reviewer_counts[item["itemId"]][2] for item in items
            ),
            "uniqueReviewerCount": unique_reviewers,
            "duplicateReviewerRevisionCount": duplicate_revisions,
            "conflictingReviewerHistoryItems": sum(
                reviewer_counts[item["itemId"]][3] for item in items
            ),
            "acceptabilityResolvedGradeUnresolved": partial_grade,
        },
        "denominatorsByConversationLength": length_rows,
    }


def _fact_calibration_scope(
    items: Sequence[dict[str, Any]],
    human: Mapping[str, dict[str, Any]],
    reviewer_counts: Mapping[str, tuple[int, int, int, bool]],
    judge: Mapping[tuple[str, str | None], dict[str, Any]],
    judge_spec_id: str | None,
    uncertainty: dict[str, Any] | None,
) -> dict[str, Any]:
    confusion = Counter()
    false_negatives: list[str] = []
    false_positives: list[str] = []
    human_resolved = comparable = 0
    opportunities = Counter()
    fn_rows: list[tuple[Mapping[str, Any], float]] = []
    fp_rows: list[tuple[Mapping[str, Any], float]] = []
    for item in items:
        item_id = item["itemId"]
        opportunities[_factual_response_requirement_key(item)] += 1
        truth = human.get(item_id, {"decision": None})["decision"]
        if truth in {"PASS", "FAIL"}:
            human_resolved += 1
        prediction_record = judge.get((item_id, judge_spec_id))
        if prediction_record is not None and prediction_record["status"] == "NOT_APPLICABLE":
            opportunities["judgeNotApplicable"] += 1
        prediction = (
            _resolved_value(prediction_record, "fact_memory_consistency")["decision"]
            if prediction_record is not None
            else None
        )
        if truth in {"PASS", "FAIL"} and prediction in {"PASS", "FAIL"}:
            comparable += 1
            confusion[(truth, prediction)] += 1
            if truth == "FAIL":
                missed = prediction == "PASS"
                fn_rows.append((item, float(missed)))
                if missed:
                    false_negatives.append(item_id)
            else:
                false_alarm = prediction == "FAIL"
                fp_rows.append((item, float(false_alarm)))
                if false_alarm:
                    false_positives.append(item_id)
    tp = confusion[("FAIL", "FAIL")]
    fn = confusion[("FAIL", "PASS")]
    fp = confusion[("PASS", "FAIL")]
    tn = confusion[("PASS", "PASS")]
    length_rows: list[dict[str, Any]] = []
    length_groups: dict[int | None, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        length_groups[item["grouping"]["conversationLengthTurns"]].append(item)
    for length, members in sorted(
        length_groups.items(), key=lambda pair: (pair[0] is None, pair[0] or 0)
    ):
        denominators = Counter()
        for item in members:
            denominators[_factual_response_requirement_key(item)] += 1
            truth = human.get(item["itemId"], {"decision": None})["decision"]
            prediction_record = judge.get((item["itemId"], judge_spec_id))
            if (
                prediction_record is not None
                and prediction_record["status"] == "NOT_APPLICABLE"
            ):
                denominators["judgeNotApplicable"] += 1
            prediction = (
                _resolved_value(prediction_record, "fact_memory_consistency")["decision"]
                if prediction_record is not None
                else None
            )
            denominators["frozenItems"] += 1
            if truth in {"PASS", "FAIL"}:
                denominators["humanDecisionResolved"] += 1
                if prediction in {"PASS", "FAIL"}:
                    denominators["comparablePairs"] += 1
        length_rows.append(
            {
                "conversationLengthTurns": length,
                **{
                    field: denominators[field]
                    for field in (
                        "frozenItems",
                        "humanDecisionResolved",
                        "comparablePairs",
                        "factualResponseRequired",
                        "factualResponseNotRequired",
                        "factualResponseRequirementUnknown",
                        "judgeNotApplicable",
                    )
                },
            }
        )
    return {
        "factDecisions": {
            "confusion": {
                "humanFAIL_judgeFAIL": tp,
                "humanFAIL_judgePASS": fn,
                "humanPASS_judgeFAIL": fp,
                "humanPASS_judgePASS": tn,
            },
            "humanResolved": human_resolved,
            "comparablePairs": comparable,
            "judgeCoverage": _rate(comparable, human_resolved),
            "precision": _rate(tp, tp + fp),
            "recall": _rate(tp, tp + fn),
            "falseNegativeRate": _rate(fn, tp + fn),
            "falsePositiveRate": _rate(fp, fp + tn),
            "falseNegativeItemRefs": sorted(false_negatives),
            "falsePositiveItemRefs": sorted(false_positives),
            "uncertainty": {
                "falseNegativeRate": _descriptive_uncertainty(fn_rows, uncertainty),
                "falsePositiveRate": _descriptive_uncertainty(fp_rows, uncertainty),
            },
        },
        "humanResolution": {
            "rawTrustedLabelCount": sum(
                reviewer_counts[item["itemId"]][2] for item in items
            ),
            "uniqueReviewerCount": sum(
                reviewer_counts[item["itemId"]][0] for item in items
            ),
            "duplicateReviewerRevisionCount": sum(
                reviewer_counts[item["itemId"]][1] for item in items
            ),
            "conflictingReviewerHistoryItems": sum(
                reviewer_counts[item["itemId"]][3] for item in items
            ),
        },
        "factualResponseOpportunity": {
            "factualResponseRequired": opportunities["factualResponseRequired"],
            "factualResponseNotRequired": opportunities[
                "factualResponseNotRequired"
            ],
            "factualResponseRequirementUnknown": opportunities[
                "factualResponseRequirementUnknown"
            ],
            "judgeNotApplicable": opportunities["judgeNotApplicable"],
            "observedNotApplicableRate": _rate(
                opportunities["judgeNotApplicable"], len(items)
            ),
        },
        "denominatorsByConversationLength": length_rows,
    }


def _metric_value(
    scope: Mapping[str, Any], metric: str
) -> tuple[float | None, dict[str, Any] | None]:
    if metric.startswith("bad") or metric.startswith("ordinal"):
        if scope["scope"]["dimension"] != "sequential_fit":
            return None, None
        if metric == "badFalseNegativeRate":
            section = scope["badDetection"]
            return section["falseNegativeRate"], section["uncertainty"]["falseNegativeRate"]
        if metric == "badFalsePositiveRate":
            section = scope["badDetection"]
            return section["falsePositiveRate"], section["uncertainty"]["falsePositiveRate"]
        if metric == "badJudgeCoverage":
            return scope["badDetection"]["judgeCoverage"], None
        if metric == "ordinalDisagreementRate":
            section = scope["ordinalGrades"]
            return section["disagreementRate"], section["uncertainty"]["disagreementRate"]
        if metric == "ordinalJudgeCoverage":
            return scope["ordinalGrades"]["judgeCoverage"], None
    if scope["scope"]["dimension"] != "fact_memory_consistency":
        return None, None
    section = scope["factDecisions"]
    if metric == "factFalseNegativeRate":
        return section["falseNegativeRate"], section["uncertainty"]["falseNegativeRate"]
    if metric == "factFalsePositiveRate":
        return section["falsePositiveRate"], section["uncertainty"]["falsePositiveRate"]
    if metric == "factJudgeCoverage":
        return section["judgeCoverage"], None
    return None, None


def _metric_applicable(metric: str, dimension: str) -> bool:
    if dimension == "sequential_fit":
        return metric.startswith("bad") or metric.startswith("ordinal")
    return metric.startswith("fact")


def _uncertainty_backed_metric(metric: str) -> bool:
    return metric in {
        "badFalseNegativeRate",
        "badFalsePositiveRate",
        "ordinalDisagreementRate",
        "factFalseNegativeRate",
        "factFalsePositiveRate",
    }


def _qualification_result(
    policy: Mapping[str, Any],
    items: Sequence[dict[str, Any]],
    scopes: Sequence[dict[str, Any]],
    judge_rows: Sequence[dict[str, Any]],
    trusted_count: int,
    unmatched_inventory: int,
    frozen_specs: set[str],
) -> tuple[str, list[str], dict[str, Any] | None]:
    qualification = policy["qualification"]
    global_reasons: set[str] = set()
    if trusted_count == 0:
        global_reasons.add("NO_TRUSTED_HUMAN_RECORDS")
    if unmatched_inventory:
        global_reasons.add("TRUSTED_HUMAN_INVENTORY_RECORD_MISSING")
    if qualification is None:
        if any(
            diagnostic["status"] == "DISAGREEMENT"
            for diagnostic in policy["stabilityDiagnostics"]
        ):
            global_reasons.add("STABILITY_DISAGREEMENT")
        if any(
            diagnostic["status"] == "NOT_RUN"
            for diagnostic in policy["stabilityDiagnostics"]
        ):
            global_reasons.add("STABILITY_NOT_RUN")
        global_reasons.add("QUALIFICATION_POLICY_NOT_PREDECLARED")
    else:
        population_ids = sorted(item["itemId"] for item in items)
        if qualification["evaluationPopulation"]["itemIdsSha256"] != canonical_sha256(
            population_ids
        ):
            global_reasons.add("POPULATION_ITEM_UNIVERSE_MISMATCH")
        manifest = qualification["familySplitManifest"]
        if manifest["holdoutItemIds"] != population_ids:
            global_reasons.add("HOLDOUT_ITEM_MEMBERSHIP_MISMATCH")
        known_families = sorted(
            {
                item["grouping"]["groupId"]
                for item in items
                if item["grouping"]["groupId"] is not None
            }
        )
        if manifest["holdoutFamilyIds"] != known_families:
            global_reasons.add("HOLDOUT_FAMILY_MEMBERSHIP_MISMATCH")
        held_out = qualification["heldOutSplit"]
        if any(
            any(item["split"][key] != held_out[key] for key in held_out)
            for item in items
        ):
            global_reasons.add("HELD_OUT_SPLIT_MISMATCH")
        approval = policy["policyApproval"]
        if approval is None:
            global_reasons.add("POLICY_APPROVAL_NOT_PROVIDED")
        else:
            holdout_ids = set(manifest["holdoutItemIds"])
            attempt_times = [
                _timestamp(row["recordedAt"], "judge record recordedAt")
                for row in judge_rows
                if row["origin"] == "LLM" and row["itemId"] in holdout_ids
            ]
            if attempt_times and _timestamp(
                approval["approvedAt"], "policy.policyApproval.approvedAt"
            ) >= min(attempt_times):
                global_reasons.add("POLICY_NOT_APPROVED_BEFORE_JUDGE_ATTEMPTS")

    items_by_id = {item["itemId"]: item for item in items}
    all_evaluations: list[dict[str, Any]] = []
    all_reasons = set(global_reasons)
    for scope in scopes:
        reasons = set(global_reasons)
        scope_ids = set(scope["scope"]["itemIds"])
        scope_items = [items_by_id[item_id] for item_id in sorted(scope_ids)]
        dimension = scope["scope"]["dimension"]
        judge_spec_id = scope["scope"]["judgeSpecId"]
        if scope["humanResolution"]["rawTrustedLabelCount"] == 0:
            reasons.add("NO_TRUSTED_HUMAN_RECORDS_IN_SCOPE")
        if judge_spec_id is None:
            reasons.add("JUDGE_INSTRUMENT_NOT_PROVIDED")
        elif judge_spec_id not in frozen_specs:
            reasons.add("JUDGE_SPEC_NOT_FROZEN")
        if qualification is not None:
            groups = {
                item["grouping"]["groupId"]
                for item in scope_items
                if item["grouping"]["groupId"] is not None
            }
            if any(item["grouping"]["groupId"] is None for item in scope_items):
                reasons.add("UNKNOWN_LINEAGE")
            if any(
                item["split"]["samplingStratum"] in {None, "UNKNOWN"}
                for item in scope_items
            ):
                reasons.add("UNKNOWN_SAMPLING_STRATUM")
            if len(groups) < qualification["minimumIndependentFamilies"]:
                reasons.add("INSUFFICIENT_INDEPENDENT_FAMILIES")
            relevant_stability = [
                diagnostic
                for diagnostic in policy["stabilityDiagnostics"]
                if diagnostic["dimension"] == dimension
                and diagnostic["judgeSpecId"] == judge_spec_id
                and set(diagnostic["itemRefs"]).issubset(scope_ids)
            ]
            if not relevant_stability:
                reasons.add("STABILITY_NOT_PROVIDED")
            if any(row["status"] == "DISAGREEMENT" for row in relevant_stability):
                reasons.add("STABILITY_DISAGREEMENT")
            if any(row["status"] == "NOT_RUN" for row in relevant_stability):
                reasons.add("STABILITY_NOT_RUN")

            evaluations: list[dict[str, Any]] = []
            applicable_metrics = 0
            uncertainty_metrics = 0
            for metric, limit in qualification["metricLimits"].items():
                if not _metric_applicable(metric, dimension):
                    evaluations.append(
                        {
                            "metric": metric,
                            "applicability": "NOT_APPLICABLE",
                            "point": None,
                            "comparisonValue": None,
                            "direction": limit["direction"],
                            "limit": limit["value"],
                            "uncertaintyStatus": None,
                            "passed": None,
                        }
                    )
                    continue
                applicable_metrics += 1
                uses_uncertainty = _uncertainty_backed_metric(metric)
                uncertainty_metrics += int(uses_uncertainty)
                point, uncertainty = _metric_value(scope, metric)
                row = {
                    "metric": metric,
                    "applicability": "APPLICABLE",
                    "point": point,
                    "comparisonValue": None,
                    "direction": limit["direction"],
                    "limit": limit["value"],
                    "uncertaintyStatus": (
                        uncertainty["status"] if uncertainty is not None else None
                    ),
                    "passed": None,
                }
                if point is None:
                    reasons.add(f"METRIC_NOT_ESTIMATED:{metric}")
                    if uses_uncertainty:
                        reasons.add(
                            f"UNCERTAINTY_BACKED_METRIC_NOT_ESTIMATED:{metric}"
                        )
                    evaluations.append(row)
                    continue
                comparison_value = point
                if uses_uncertainty:
                    if (
                        uncertainty is None
                        or uncertainty["status"] != "DESCRIPTIVE"
                        or uncertainty["interval"] is None
                    ):
                        reasons.add(
                            f"UNCERTAINTY_BACKED_METRIC_NOT_ESTIMATED:{metric}"
                        )
                        evaluations.append(row)
                        continue
                    comparison_value = uncertainty["interval"][
                        "upper" if limit["direction"] == "MAXIMUM" else "lower"
                    ]
                passed = (
                    comparison_value <= limit["value"]
                    if limit["direction"] == "MAXIMUM"
                    else comparison_value >= limit["value"]
                )
                row["comparisonValue"] = comparison_value
                row["passed"] = passed
                if not passed:
                    reasons.add(f"METRIC_LIMIT_NOT_MET:{metric}")
                evaluations.append(row)
            if applicable_metrics == 0:
                reasons.add("NO_APPLICABLE_QUALIFICATION_METRIC")
            if uncertainty_metrics == 0:
                reasons.add("UNCERTAINTY_BACKED_METRIC_NOT_DECLARED")
            scope["qualification"] = {
                "metricEvaluations": evaluations,
                "minimumIndependentFamilies": qualification[
                    "minimumIndependentFamilies"
                ],
            }
        else:
            scope["qualification"] = None
        scope["qualificationReasons"] = sorted(reasons)
        scope["calibrationStatus"] = (
            "NOT_VALIDATED"
            if qualification is None
            else ("INSUFFICIENT" if reasons else "VALIDATED")
        )
        all_reasons.update(reasons)
        if scope["qualification"] is not None:
            all_evaluations.extend(
                {
                    "dimension": dimension,
                    "judgeSpecId": judge_spec_id,
                    "productScope": copy.deepcopy(scope["scope"]["productScope"]),
                    **row,
                }
                for row in scope["qualification"]["metricEvaluations"]
            )

    if qualification is None:
        status = "NOT_VALIDATED"
        detail = None
    else:
        if not scopes:
            all_reasons.add("NO_CALIBRATION_SCOPE")
        status = (
            "VALIDATED"
            if scopes and all(scope["calibrationStatus"] == "VALIDATED" for scope in scopes)
            else "INSUFFICIENT"
        )
        detail = {
            "useCase": qualification["useCase"],
            "evaluationPopulation": copy.deepcopy(
                qualification["evaluationPopulation"]
            ),
            "familySplitManifest": copy.deepcopy(
                qualification["familySplitManifest"]
            ),
            "minimumIndependentFamilies": qualification[
                "minimumIndependentFamilies"
            ],
            "metricLimits": qualification["metricLimits"],
            "metricEvaluations": sorted(
                all_evaluations,
                key=lambda row: (
                    row["dimension"],
                    row["judgeSpecId"] or "",
                    json.dumps(row["productScope"], sort_keys=True),
                    row["metric"],
                ),
            ),
            "approvedPolicyEvidence": copy.deepcopy(policy["policyApproval"]),
        }
    return status, sorted(all_reasons), detail


def calibrate(
    frozen_items: object,
    human_records: object,
    judge_records: object,
    policy: object,
) -> dict[str, object]:
    """Compare one frozen Judge instrument with separately trusted HUMAN records."""

    normalized_policy = _validate_policy(policy)
    items, item_index = _normalize_items(frozen_items)
    human_rows = _validated_records(human_records, item_index, "human_records")
    judge_rows = _validated_records(judge_records, item_index, "judge_records")
    trusted, exclusions, matched_inventory, human_diagnostics = _trusted_human_records(
        human_rows, normalized_policy["trustedHumanRecords"], item_index
    )
    for row in judge_rows:
        if row["origin"] != "LLM":
            exclusions.append(
                {
                    "judgmentId": row["judgmentId"],
                    "itemId": row["itemId"],
                    "reason": "JUDGE_ORIGIN_NOT_LLM",
                }
            )
    empirical_judge = [row for row in judge_rows if row["origin"] == "LLM"]
    selected_judge = _select_judge_attempts(
        empirical_judge, normalized_policy["attemptSelection"]
    )
    trusted_by_item: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for row, entry in trusted:
        trusted_by_item[row["itemId"]].append((row, entry))
    human_resolved: dict[str, dict[str, Any]] = {}
    reviewer_counts: dict[str, tuple[int, int, int, bool]] = {}
    for item in items:
        item_rows = trusted_by_item.get(item["itemId"], [])
        resolved, reviewer_count, duplicate_count, conflicting_history = (
            _resolve_human_item(item_rows, item["dimension"])
        )
        human_resolved[item["itemId"]] = resolved
        reviewer_counts[item["itemId"]] = (
            reviewer_count,
            duplicate_count,
            len(item_rows),
            conflicting_history,
        )

    specs = {spec["judgeSpecId"]: spec for spec in normalized_policy["judgeSpecs"]}
    available_instruments = sorted(
        {(row["dimension"], row["judgeSpecId"]) for row in empirical_judge}
        | {(spec["dimension"], spec_id) for spec_id, spec in specs.items()}
    )
    stability = _validate_stability(
        normalized_policy["stabilityDiagnostics"],
        item_index,
        set(available_instruments),
    )
    instrument_dimensions = {dimension for dimension, _ in available_instruments}
    missing_instruments = [
        (dimension, None)
        for dimension in sorted({item["dimension"] for item in items})
        if dimension not in instrument_dimensions
    ]
    instruments = [*available_instruments, *missing_instruments]
    uncertainty = (
        normalized_policy["qualification"]["uncertainty"]
        if normalized_policy["qualification"] is not None
        else None
    )
    grouped_scopes: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    for dimension, judge_spec_id in instruments:
        for item in items:
            if item["dimension"] != dimension:
                continue
            split_scope = {
                field: item["split"][field]
                for field in (
                    "name",
                    "assignmentVersion",
                    "samplingPolicyId",
                    "samplingPolicyVersion",
                )
            }
            scope = {
                "unit": item["unit"],
                "dimension": dimension,
                "rubricVersion": item["rubricVersion"],
                "evidenceView": item["evidenceView"],
                "judgeSpecId": judge_spec_id,
                "productScope": copy.deepcopy(item["productScope"]),
                "split": split_scope,
            }
            key = json.dumps(
                scope, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            grouped_scopes.setdefault(key, (scope, []))[1].append(item)
    scopes: list[dict[str, Any]] = []
    for key in sorted(grouped_scopes):
        scope, scope_items = grouped_scopes[key]
        dimension = scope["dimension"]
        judge_spec_id = scope["judgeSpecId"]
        base = {
            "scope": {
                **scope,
                "itemIds": sorted(item["itemId"] for item in scope_items),
                "snapshotIds": sorted(
                    {item["snapshot"]["snapshotId"] for item in scope_items}
                ),
            },
            "lineage": {
                "knownIndependentFamilies": len(
                    {
                        item["grouping"]["groupId"]
                        for item in scope_items
                        if item["grouping"]["groupId"] is not None
                    }
                ),
                "unknownLineageItems": sum(
                    item["grouping"]["groupId"] is None for item in scope_items
                ),
                "knownSamplingStrata": sorted(
                    {
                        item["split"]["samplingStratum"]
                        for item in scope_items
                        if item["split"]["samplingStratum"] not in {None, "UNKNOWN"}
                    }
                ),
                "unknownSplitItems": sum(
                    item["split"]["samplingStratum"] in {None, "UNKNOWN"}
                    for item in scope_items
                ),
            },
        }
        if dimension == "sequential_fit":
            base.update(
                _quality_calibration_scope(
                    scope_items,
                    human_resolved,
                    reviewer_counts,
                    selected_judge,
                    judge_spec_id,
                    uncertainty,
                )
            )
        else:
            base.update(
                _fact_calibration_scope(
                    scope_items,
                    human_resolved,
                    reviewer_counts,
                    selected_judge,
                    judge_spec_id,
                    uncertainty,
                )
            )
        scopes.append(base)
    unmatched_inventory = len(normalized_policy["trustedHumanRecords"]) - len(matched_inventory)
    calibration_status, reasons, qualification = _qualification_result(
        normalized_policy,
        items,
        scopes,
        judge_rows,
        len(trusted),
        unmatched_inventory,
        set(specs),
    )
    return {
        "schemaVersion": JUDGE_CALIBRATION_SCHEMA_VERSION,
        "policy": {
            "policyId": normalized_policy["policyId"],
            "policyVersion": normalized_policy["policyVersion"],
            "attemptSelection": normalized_policy["attemptSelection"],
            "humanResolution": normalized_policy["humanResolution"],
        },
        "executionStatus": "COMPLETED",
        "calibrationStatus": calibration_status,
        "qualityDecision": "HOLD",
        "productApproval": "NOT_EVALUATED",
        "qualificationReasons": reasons,
        "qualification": qualification,
        "evaluatedDimensions": sorted({item["dimension"] for item in items}),
        "dataOrigins": {
            "items": sorted({item["origin"] for item in items}),
            "humanRecords": sorted({row["origin"] for row in human_rows}),
            "judgeRecords": sorted({row["origin"] for row in judge_rows}),
        },
        "trustedHumanRecordCount": len(trusted),
        "humanRecordDiagnostics": human_diagnostics,
        "trustedHumanRecords": sorted(
            [
                {
                    "judgmentId": row["judgmentId"],
                    "itemId": row["itemId"],
                    "reviewerRef": row["humanProvenance"]["reviewerRef"],
                    "sourceSystem": entry["sourceSystem"],
                    "sourceRecordId": entry["sourceRecordId"],
                    "sourceRevision": entry["sourceRevision"],
                    "recordRole": entry["recordRole"],
                    "adjudicationRecordId": row["adjudicationRecordId"],
                }
                for row, entry in trusted
            ],
            key=lambda row: row["judgmentId"],
        ),
        "unmatchedTrustedInventoryCount": unmatched_inventory,
        "evidenceExclusions": sorted(
            exclusions, key=lambda row: (row["reason"], row["judgmentId"])
        ),
        "stability": stability,
        "scopes": scopes,
    }


__all__ = [
    "CALIBRATION_POLICY_SCHEMA_VERSION",
    "JUDGE_CALIBRATION_SCHEMA_VERSION",
    "JudgeCalibrationError",
    "calibrate",
]

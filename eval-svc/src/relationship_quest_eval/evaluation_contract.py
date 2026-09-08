"""Versioned, offline validation for one committed TURN evaluation.

Validation establishes structural integrity and evidence lineage. It deliberately
does not decide whether quoted evidence semantically supports a judgment.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Never

EVALUATION_ITEM_SCHEMA_VERSION = "rqc-turn-evaluation-item-v1"
EVALUATION_ITEM_SCHEMA_VERSION_V2 = "rqc-turn-evaluation-item-v2"
EVALUATION_JUDGMENT_SCHEMA_VERSION = "rqc-turn-judgment-v1"
TURN_RUBRIC_VERSION = "rqc-turn-evaluation-rubric-v1"
SUPPORTED_DIMENSIONS = frozenset({"fact_memory_consistency", "sequential_fit"})

EVIDENCE_REFERENCE_ALLOWLIST: dict[str, frozenset[str]] = {
    "OUTPUT_QUOTE": frozenset({"COMMITTED_OUTPUT"}),
    "CONTEXT_QUOTE": frozenset({"CURRENT_USER_INPUT", "TRANSCRIPT_TURN"}),
    "PROTECTED_FACT": frozenset({"PROTECTED_FACT"}),
    "CORRECTION_RECORD": frozenset(
        {"CURRENT_USER_INPUT", "TRANSCRIPT_TURN", "PROTECTED_FACT"}
    ),
    "COVERAGE_RECORD": frozenset({"CONTEXT_COVERAGE"}),
    "GENERATION_CONTEXT": frozenset({"GENERATION_RECEIPT"}),
}

_ITEM_KEYS = {
    "schemaVersion",
    "itemId",
    "origin",
    "unit",
    "dimension",
    "rubricVersion",
    "evidenceView",
    "productScope",
    "grouping",
    "split",
    "subjectRefs",
    "snapshot",
}
_ITEM_V2_KEYS = _ITEM_KEYS | {"factualResponseRequired"}
_JUDGMENT_KEYS = {
    "schemaVersion",
    "judgmentId",
    "attemptId",
    "recordedAt",
    "itemId",
    "snapshotId",
    "unit",
    "dimension",
    "evidenceView",
    "rubricVersion",
    "outputSha256",
    "judgeSpecId",
    "origin",
    "status",
    "verdict",
    "acceptability",
    "gradeStatus",
    "score",
    "reasonCode",
    "severity",
    "eventIds",
    "outputEvidenceRefs",
    "contextEvidenceRefs",
    "claimJudgments",
    "unresolvedClaimIds",
    "noCheckableClaimRationale",
    "humanProvenance",
    "adjudicationRecordId",
}


class EvaluationContractError(ValueError):
    """Raised when an evaluation item or judgment violates the versioned contract."""


def canonical_sha256(value: object) -> str:
    """Return a stable SHA-256 for JSON-compatible content."""

    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise EvaluationContractError(f"value is not canonical JSON: {error}") from error
    return hashlib.sha256(encoded).hexdigest()


def sha256_text(text: str) -> str:
    if not isinstance(text, str):
        raise EvaluationContractError("text must be a string")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _without(value: Mapping[str, Any], field: str) -> dict[str, Any]:
    return {key: copy.deepcopy(item) for key, item in value.items() if key != field}


def identify_evaluation_item(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return a detached item with content-derived snapshot and item identities."""

    result = copy.deepcopy(dict(document))
    snapshot = _mapping(result.get("snapshot"), "snapshot")
    snapshot["snapshotId"] = "sha256:" + canonical_sha256(_without(snapshot, "snapshotId"))
    result["itemId"] = "sha256:" + canonical_sha256(_without(result, "itemId"))
    return result


def identify_judgment(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return a detached judgment with a content-derived identity."""

    result = copy.deepcopy(dict(document))
    result["judgmentId"] = "sha256:" + canonical_sha256(_without(result, "judgmentId"))
    return result


def _fail(message: str) -> Never:
    raise EvaluationContractError(message)


def _mapping(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        _fail(f"{path} must be an array")
    return value


def _closed(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        _fail(f"{path} has unknown fields: {', '.join(unknown)}")
    missing = sorted(allowed - set(value))
    if missing:
        _fail(f"{path} is missing fields: {', '.join(missing)}")


def _text(value: object, path: str, *, nullable: bool = False) -> str | None:
    if nullable and value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        _fail(f"{path} must be a nonempty string")
    return value


def _enum(value: object, allowed: set[str] | frozenset[str], path: str) -> str:
    if value not in allowed:
        _fail(f"{path} must be one of {sorted(allowed)}")
    return str(value)


def _timestamp(value: object, path: str) -> datetime:
    text = _text(value, path)
    assert text is not None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise EvaluationContractError(f"{path} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None:
        _fail(f"{path} must include a timezone")
    return parsed


def _string_list(value: object, path: str, *, unique: bool = True) -> list[str]:
    items = _list(value, path)
    for index, item in enumerate(items):
        _text(item, f"{path}[{index}]")
    if unique and len(items) != len(set(items)):
        _fail(f"{path} must not contain duplicates")
    return items


def _verify_identity(document: Mapping[str, Any], field: str, path: str) -> None:
    expected = "sha256:" + canonical_sha256(_without(document, field))
    if document.get(field) != expected:
        _fail(f"{path}.{field} does not match canonical content ({expected})")


def _validate_product_metadata(document: dict[str, Any]) -> None:
    product = _mapping(document["productScope"], "item.productScope")
    _closed(
        product,
        {
            "product",
            "surface",
            "releaseRef",
            "targetCharacterRef",
            "characterContractVersion",
            "relationshipStage",
            "relationshipContractVersion",
            "productContractVersion",
        },
        "item.productScope",
    )
    if product["product"] != "RELATIONSHIP_QUEST_CHAT":
        _fail("item.productScope.product must be RELATIONSHIP_QUEST_CHAT")
    for field in (
        "surface",
        "releaseRef",
        "targetCharacterRef",
        "characterContractVersion",
        "relationshipStage",
        "relationshipContractVersion",
        "productContractVersion",
    ):
        _text(product[field], f"item.productScope.{field}", nullable=True)

    grouping = _mapping(document["grouping"], "item.grouping")
    _closed(
        grouping,
        {"groupId", "memberIndex", "conversationLengthTurns"},
        "item.grouping",
    )
    _text(grouping["groupId"], "item.grouping.groupId", nullable=True)
    member_index = grouping["memberIndex"]
    if member_index is not None and (
        isinstance(member_index, bool)
        or not isinstance(member_index, int)
        or member_index < 0
    ):
        _fail("item.grouping.memberIndex must be a nonnegative integer or null")
    length = grouping["conversationLengthTurns"]
    if length is not None and (
        isinstance(length, bool) or not isinstance(length, int) or length < 1
    ):
        _fail("item.grouping.conversationLengthTurns must be a positive integer or null")

    split = _mapping(document["split"], "item.split")
    _closed(
        split,
        {
            "name",
            "assignmentVersion",
            "samplingPolicyId",
            "samplingPolicyVersion",
            "samplingStratum",
        },
        "item.split",
    )
    for field in (
        "name",
        "assignmentVersion",
        "samplingPolicyId",
        "samplingPolicyVersion",
        "samplingStratum",
    ):
        _text(split[field], f"item.split.{field}", nullable=True)

    if document["subjectRefs"] is None:
        return
    subject = _mapping(document["subjectRefs"], "item.subjectRefs")
    _closed(
        subject,
        {"system", "scope", "traceId", "observationId"},
        "item.subjectRefs",
    )
    if subject["system"] != "LANGFUSE":
        _fail("item.subjectRefs.system must be LANGFUSE")
    scope = _enum(subject["scope"], {"TRACE", "OBSERVATION"}, "item.subjectRefs.scope")
    _text(subject["traceId"], "item.subjectRefs.traceId")
    observation_id = _text(
        subject["observationId"], "item.subjectRefs.observationId", nullable=True
    )
    if scope == "TRACE" and observation_id is not None:
        _fail("item.subjectRefs TRACE scope must have null observationId")
    if scope == "OBSERVATION" and observation_id is None:
        _fail("item.subjectRefs OBSERVATION scope requires observationId")


def _validate_sources(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    records = _list(snapshot["sourceRecords"], "item.snapshot.sourceRecords")
    if not records:
        _fail("item.snapshot.sourceRecords must not be empty")
    sources: dict[str, dict[str, Any]] = {}
    sequences: list[int] = []
    source_types = {
        "PROTECTED_FACT",
        "TRANSCRIPT_TURN",
        "CURRENT_USER_INPUT",
        "COMMITTED_OUTPUT",
        "GENERATION_RECEIPT",
        "CONTEXT_COVERAGE",
    }
    fixed_speakers = {
        "PROTECTED_FACT": "PRODUCT",
        "CURRENT_USER_INPUT": "USER",
        "COMMITTED_OUTPUT": "CHARACTER",
        "GENERATION_RECEIPT": "SYSTEM",
        "CONTEXT_COVERAGE": "SYSTEM",
    }
    for index, raw in enumerate(records):
        path = f"item.snapshot.sourceRecords[{index}]"
        record = _mapping(raw, path)
        allowed = {
            "sourceId",
            "sourceType",
            "speaker",
            "occurredAt",
            "sequence",
            "text",
            "contentSha256",
        }
        if record.get("sourceType") == "COMMITTED_OUTPUT":
            allowed.add("commitStatus")
        _closed(record, allowed, path)
        source_id = _text(record["sourceId"], f"{path}.sourceId")
        assert source_id is not None
        if source_id in sources:
            _fail(f"{path}.sourceId is duplicated: {source_id}")
        _enum(record["sourceType"], source_types, f"{path}.sourceType")
        _enum(
            record["speaker"],
            {"USER", "CHARACTER", "PRODUCT", "SYSTEM", "UNKNOWN"},
            f"{path}.speaker",
        )
        expected_speaker = fixed_speakers.get(record["sourceType"])
        if expected_speaker is not None and record["speaker"] != expected_speaker:
            _fail(
                f"{path} sourceType {record['sourceType']} requires speaker "
                f"{expected_speaker}"
            )
        if record["sourceType"] == "TRANSCRIPT_TURN" and record["speaker"] not in {
            "USER",
            "CHARACTER",
        }:
            _fail(f"{path} sourceType TRANSCRIPT_TURN requires speaker USER or CHARACTER")
        _timestamp(record["occurredAt"], f"{path}.occurredAt")
        sequence = record["sequence"]
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
            _fail(f"{path}.sequence must be a nonnegative integer")
        sequences.append(sequence)
        text = _text(record["text"], f"{path}.text")
        assert text is not None
        if record["contentSha256"] != sha256_text(text):
            _fail(f"{path}.contentSha256 does not match original text")
        if record["sourceType"] == "COMMITTED_OUTPUT" and record["commitStatus"] != "COMMITTED":
            _fail(f"{path}.commitStatus must be COMMITTED")
        sources[source_id] = record
    if sequences != sorted(sequences) or len(sequences) != len(set(sequences)):
        _fail("item.snapshot.sourceRecords sequence must be unique and ordered")
    return sources


def _source_refs(value: object, path: str, sources: Mapping[str, Any]) -> list[str]:
    refs = _string_list(value, path)
    missing = [ref for ref in refs if ref not in sources]
    if missing:
        _fail(f"{path} references unknown source IDs: {', '.join(missing)}")
    return refs


def _validate_facts(snapshot: dict[str, Any], sources: dict[str, dict[str, Any]]) -> None:
    facts = _list(snapshot["protectedFacts"], "item.snapshot.protectedFacts")
    fact_ids: set[str] = set()
    for index, raw in enumerate(facts):
        path = f"item.snapshot.protectedFacts[{index}]"
        fact = _mapping(raw, path)
        _closed(
            fact,
            {
                "factId",
                "subjectRef",
                "predicate",
                "value",
                "validFrom",
                "validUntil",
                "correctionAuthority",
                "evidenceSourceRefs",
            },
            path,
        )
        fact_id = _text(fact["factId"], f"{path}.factId")
        assert fact_id is not None
        if fact_id in fact_ids:
            _fail(f"{path}.factId is duplicated")
        fact_ids.add(fact_id)
        for field in ("subjectRef", "predicate", "value", "correctionAuthority"):
            _text(fact[field], f"{path}.{field}")
        _timestamp(fact["validFrom"], f"{path}.validFrom")
        if fact["validUntil"] is not None:
            _timestamp(fact["validUntil"], f"{path}.validUntil")
        refs = _source_refs(fact["evidenceSourceRefs"], f"{path}.evidenceSourceRefs", sources)
        if not refs or any(sources[ref]["sourceType"] != "PROTECTED_FACT" for ref in refs):
            _fail(f"{path}.evidenceSourceRefs must reference protected fact sources")

    details = _list(snapshot["openWorldDetails"], "item.snapshot.openWorldDetails")
    detail_ids: set[str] = set()
    for index, raw in enumerate(details):
        path = f"item.snapshot.openWorldDetails[{index}]"
        detail = _mapping(raw, path)
        _closed(
            detail,
            {"detailId", "subjectRef", "description", "status", "evidenceSourceRefs"},
            path,
        )
        detail_id = _text(detail["detailId"], f"{path}.detailId")
        assert detail_id is not None
        if detail_id in detail_ids:
            _fail(f"{path}.detailId is duplicated")
        detail_ids.add(detail_id)
        _text(detail["subjectRef"], f"{path}.subjectRef")
        _text(detail["description"], f"{path}.description")
        _enum(detail["status"], {"ASSERTED", "UNSPECIFIED", "UNKNOWN"}, f"{path}.status")
        _source_refs(detail["evidenceSourceRefs"], f"{path}.evidenceSourceRefs", sources)

    corrections = _list(snapshot["corrections"], "item.snapshot.corrections")
    correction_ids: set[str] = set()
    targets = fact_ids | detail_ids
    for index, raw in enumerate(corrections):
        path = f"item.snapshot.corrections[{index}]"
        correction = _mapping(raw, path)
        _closed(
            correction,
            {
                "correctionId",
                "targetRefs",
                "authority",
                "occurredAt",
                "text",
                "evidenceSourceRefs",
            },
            path,
        )
        correction_id = _text(correction["correctionId"], f"{path}.correctionId")
        assert correction_id is not None
        if correction_id in correction_ids:
            _fail(f"{path}.correctionId is duplicated")
        correction_ids.add(correction_id)
        target_refs = _string_list(correction["targetRefs"], f"{path}.targetRefs")
        if not target_refs or any(ref not in targets for ref in target_refs):
            _fail(f"{path}.targetRefs must identify facts or open-world details")
        _text(correction["authority"], f"{path}.authority")
        _timestamp(correction["occurredAt"], f"{path}.occurredAt")
        _text(correction["text"], f"{path}.text")
        if not _source_refs(
            correction["evidenceSourceRefs"], f"{path}.evidenceSourceRefs", sources
        ):
            _fail(f"{path}.evidenceSourceRefs must not be empty")


def _validate_coverage_and_generation(
    snapshot: dict[str, Any], sources: dict[str, dict[str, Any]]
) -> None:
    coverage = _mapping(snapshot["contextCoverage"], "item.snapshot.contextCoverage")
    _closed(
        coverage,
        {
            "sourceRef",
            "lineage",
            "startTime",
            "endTime",
            "asOfTime",
            "completeness",
            "omittedRanges",
        },
        "item.snapshot.contextCoverage",
    )
    coverage_source = _text(
        coverage["sourceRef"], "item.snapshot.contextCoverage.sourceRef", nullable=True
    )
    if coverage_source is not None and (
        coverage_source not in sources
        or sources[coverage_source]["sourceType"] != "CONTEXT_COVERAGE"
    ):
        _fail("item.snapshot.contextCoverage.sourceRef must identify a coverage source")
    _text(coverage["lineage"], "item.snapshot.contextCoverage.lineage")
    start = _timestamp(coverage["startTime"], "item.snapshot.contextCoverage.startTime")
    end = _timestamp(coverage["endTime"], "item.snapshot.contextCoverage.endTime")
    as_of = _timestamp(coverage["asOfTime"], "item.snapshot.contextCoverage.asOfTime")
    if not start <= end <= as_of:
        _fail("item.snapshot.contextCoverage times must satisfy startTime <= endTime <= asOfTime")
    completeness = _enum(
        coverage["completeness"],
        {"COMPLETE", "PARTIAL", "UNKNOWN"},
        "item.snapshot.contextCoverage.completeness",
    )
    ranges = _list(coverage["omittedRanges"], "item.snapshot.contextCoverage.omittedRanges")
    if completeness == "COMPLETE" and ranges:
        _fail("item.snapshot.contextCoverage COMPLETE cannot have omittedRanges")
    for index, raw in enumerate(ranges):
        path = f"item.snapshot.contextCoverage.omittedRanges[{index}]"
        omitted = _mapping(raw, path)
        _closed(omitted, {"startTime", "endTime", "reason"}, path)
        if _timestamp(omitted["startTime"], f"{path}.startTime") > _timestamp(
            omitted["endTime"], f"{path}.endTime"
        ):
            _fail(f"{path} startTime must not follow endTime")
        _text(omitted["reason"], f"{path}.reason")

    generation = _mapping(snapshot["generationContext"], "item.snapshot.generationContext")
    _closed(
        generation,
        {"status", "receiptSourceRef", "promptHash", "modelRef"},
        "item.snapshot.generationContext",
    )
    status = _enum(
        generation["status"],
        {"CONTEXT_PRESENT", "CONTEXT_NOT_PROVIDED", "UNKNOWN"},
        "item.snapshot.generationContext.status",
    )
    if status == "UNKNOWN":
        reference_fields = ("receiptSourceRef", "promptHash", "modelRef")
        if any(generation[field] is not None for field in reference_fields):
            _fail(
                "item.snapshot.generationContext UNKNOWN must preserve unknown references as null"
            )
        return
    receipt = _text(
        generation["receiptSourceRef"], "item.snapshot.generationContext.receiptSourceRef"
    )
    assert receipt is not None
    if receipt not in sources or sources[receipt]["sourceType"] != "GENERATION_RECEIPT":
        _fail("item.snapshot.generationContext.receiptSourceRef must identify a receipt source")
    for field in ("promptHash", "modelRef"):
        _text(generation[field], f"item.snapshot.generationContext.{field}", nullable=True)


def _validate_snapshot(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    _closed(
        snapshot,
        {
            "snapshotId",
            "asOfTime",
            "sourceRecords",
            "currentUserInputSourceId",
            "committedOutputSourceId",
            "responseContextSourceRefs",
            "protectedFacts",
            "openWorldDetails",
            "corrections",
            "contextCoverage",
            "generationContext",
        },
        "item.snapshot",
    )
    snapshot_as_of = _timestamp(snapshot["asOfTime"], "item.snapshot.asOfTime")
    sources = _validate_sources(snapshot)
    current_id = _text(
        snapshot["currentUserInputSourceId"], "item.snapshot.currentUserInputSourceId"
    )
    output_id = _text(
        snapshot["committedOutputSourceId"], "item.snapshot.committedOutputSourceId"
    )
    assert current_id is not None and output_id is not None
    if current_id not in sources or sources[current_id]["sourceType"] != "CURRENT_USER_INPUT":
        _fail("item.snapshot.currentUserInputSourceId must identify current user input")
    if output_id not in sources or sources[output_id]["sourceType"] != "COMMITTED_OUTPUT":
        _fail("item.snapshot.committedOutputSourceId must identify committed output")
    if sum(source["sourceType"] == "CURRENT_USER_INPUT" for source in sources.values()) != 1:
        _fail("item.snapshot must contain exactly one current user input")
    if sum(source["sourceType"] == "COMMITTED_OUTPUT" for source in sources.values()) != 1:
        _fail("item.snapshot must contain exactly one committed output")
    if sources[current_id]["sequence"] >= sources[output_id]["sequence"]:
        _fail("item.snapshot current user input must precede committed output")
    current_time = _timestamp(
        sources[current_id]["occurredAt"], "current user input occurredAt"
    )
    output_time = _timestamp(sources[output_id]["occurredAt"], "committed output occurredAt")
    if current_time > output_time:
        _fail("item.snapshot current user input time must not follow committed output time")
    for source in sources.values():
        if source["speaker"] == "USER" and source["sourceId"] != current_id:
            if source["sequence"] > sources[output_id]["sequence"] or _timestamp(
                source["occurredAt"], f"source {source['sourceId']} occurredAt"
            ) > output_time:
                _fail("item.snapshot cannot contain a future user message after committed output")
    context_refs = _source_refs(
        snapshot["responseContextSourceRefs"],
        "item.snapshot.responseContextSourceRefs",
        sources,
    )
    if current_id not in context_refs or output_id in context_refs:
        _fail(
            "item.snapshot.responseContextSourceRefs must include current input and exclude output"
        )
    if any(
        _timestamp(sources[ref]["occurredAt"], f"response context {ref} occurredAt")
        > output_time
        for ref in context_refs
    ):
        _fail("item.snapshot response context time must not follow committed output time")
    occurred_times = [
        _timestamp(source["occurredAt"], f"source {source['sourceId']} occurredAt")
        for source in sources.values()
    ]
    if occurred_times != sorted(occurred_times):
        _fail("item.snapshot.sourceRecords must be chronological by occurredAt")
    for source in sources.values():
        source_time = _timestamp(
            source["occurredAt"], f"source {source['sourceId']} occurredAt"
        )
        if source_time > snapshot_as_of:
            _fail("item.snapshot.asOfTime must be no earlier than every source record")
    _validate_facts(snapshot, sources)
    _validate_coverage_and_generation(snapshot, sources)
    coverage_as_of = _timestamp(
        snapshot["contextCoverage"]["asOfTime"],
        "item.snapshot.contextCoverage.asOfTime",
    )
    if coverage_as_of != snapshot_as_of:
        _fail("item.snapshot.contextCoverage.asOfTime must match snapshot.asOfTime")
    _verify_identity(snapshot, "snapshotId", "item.snapshot")
    return sources


def validate_evaluation_item(document: object) -> dict[str, Any]:
    """Validate and return a detached normalized TURN evaluation item."""

    item = copy.deepcopy(_mapping(document, "item"))
    schema_version = item.get("schemaVersion")
    if schema_version == EVALUATION_ITEM_SCHEMA_VERSION:
        _closed(item, _ITEM_KEYS, "item")
    elif schema_version == EVALUATION_ITEM_SCHEMA_VERSION_V2:
        _closed(item, _ITEM_V2_KEYS, "item")
        if item["factualResponseRequired"] is not None and not isinstance(
            item["factualResponseRequired"], bool
        ):
            _fail("item.factualResponseRequired must be boolean or null")
    else:
        _fail(
            "item.schemaVersion must be one of "
            f"{[EVALUATION_ITEM_SCHEMA_VERSION, EVALUATION_ITEM_SCHEMA_VERSION_V2]}"
        )
    _verify_identity(item, "itemId", "item")
    _enum(item["origin"], {"SYNTHETIC", "ASSISTANT_PROPOSED", "RUNTIME_CAPTURE"}, "item.origin")
    if item["unit"] != "TURN":
        _fail("item.unit must be TURN")
    _enum(item["dimension"], SUPPORTED_DIMENSIONS, "item.dimension")
    if item["rubricVersion"] != TURN_RUBRIC_VERSION:
        _fail(f"item.rubricVersion must be {TURN_RUBRIC_VERSION}")
    if item["evidenceView"] != "PRODUCT_RESPONSE":
        _fail("item.evidenceView must be PRODUCT_RESPONSE")
    _validate_product_metadata(item)
    _validate_snapshot(_mapping(item["snapshot"], "item.snapshot"))
    return item


def _validate_evidence_reference(
    raw: object,
    path: str,
    snapshot_id: str,
    snapshot: Mapping[str, Any],
    sources: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    reference = _mapping(raw, path)
    _closed(
        reference,
        {"kind", "snapshotId", "sourceId", "recordId", "quote", "start", "end"},
        path,
    )
    kind = _enum(reference["kind"], set(EVIDENCE_REFERENCE_ALLOWLIST), f"{path}.kind")
    if reference["snapshotId"] != snapshot_id:
        _fail(f"{path}.snapshotId must match the evaluated snapshotId")
    source_id = _text(reference["sourceId"], f"{path}.sourceId")
    assert source_id is not None
    if source_id not in sources:
        _fail(f"{path}.sourceId does not exist in the evaluated snapshot")
    source = sources[source_id]
    if source["sourceType"] not in EVIDENCE_REFERENCE_ALLOWLIST[kind]:
        _fail(
            f"{path}.kind {kind} cannot reference sourceType {source['sourceType']}"
        )
    record_id = _text(reference["recordId"], f"{path}.recordId", nullable=True)
    if kind in {"OUTPUT_QUOTE", "CONTEXT_QUOTE"}:
        if record_id is not None:
            _fail(f"{path}.recordId must be null for quote-only evidence")
    else:
        allowed_sources = _structured_record_sources(snapshot, kind, record_id, path)
        if source_id not in allowed_sources:
            _fail(f"{path}.sourceId does not bind the selected structured record")
    start, end = reference["start"], reference["end"]
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (start, end)):
        _fail(f"{path} span must use integer offsets")
    quote = _text(reference["quote"], f"{path}.quote")
    if not 0 <= start < end <= len(source["text"]) or source["text"][start:end] != quote:
        _fail(f"{path}.quote must equal the exact source span")
    return reference


def _validate_evidence_list(
    raw: object,
    path: str,
    snapshot_id: str,
    snapshot: Mapping[str, Any],
    sources: Mapping[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        _validate_evidence_reference(
            item,
            f"{path}[{index}]",
            snapshot_id,
            snapshot,
            sources,
        )
        for index, item in enumerate(_list(raw, path))
    ]


def _structured_record_sources(
    snapshot: Mapping[str, Any],
    kind: str,
    record_id: str | None,
    path: str,
) -> set[str]:
    if record_id is None:
        _fail(f"{path}.recordId is required for structured evidence kind {kind}")
    if kind == "PROTECTED_FACT":
        records = snapshot["protectedFacts"]
        key = "factId"
        evidence_key = "evidenceSourceRefs"
    elif kind == "CORRECTION_RECORD":
        records = snapshot["corrections"]
        key = "correctionId"
        evidence_key = "evidenceSourceRefs"
    elif kind == "GENERATION_CONTEXT":
        if record_id != "generationContext":
            _fail(f"{path}.recordId must be generationContext")
        receipt = snapshot["generationContext"]["receiptSourceRef"]
        return {receipt} if receipt is not None else set()
    elif kind == "COVERAGE_RECORD":
        if record_id != "contextCoverage":
            _fail(f"{path}.recordId must be contextCoverage")
        source = snapshot["contextCoverage"]["sourceRef"]
        return {source} if source is not None else set()
    else:  # pragma: no cover - caller has already checked the closed kind enum
        _fail(f"{path}.kind is not a structured evidence kind")
    for record in records:
        if record[key] == record_id:
            return set(record[evidence_key])
    _fail(f"{path}.recordId does not identify a structured snapshot record")


def _valid_grade(score: object) -> bool:
    return (
        not isinstance(score, bool)
        and isinstance(score, int | float)
        and math.isfinite(score)
        and score in {1, 2, 3}
        and int(score) == score
    )


def _validate_human_provenance(judgment: dict[str, Any]) -> None:
    provenance = judgment["humanProvenance"]
    if judgment["origin"] != "HUMAN":
        if provenance is not None:
            _fail("judgment.humanProvenance is allowed only for HUMAN origin")
        return
    human = _mapping(provenance, "judgment.humanProvenance")
    _closed(
        human,
        {
            "reviewerRef",
            "annotatedAt",
            "sourceSystem",
            "sourceRecordId",
            "sourceRevision",
            "verificationStatus",
        },
        "judgment.humanProvenance",
    )
    for field in ("reviewerRef", "sourceSystem", "sourceRecordId", "sourceRevision"):
        _text(human[field], f"judgment.humanProvenance.{field}")
    _timestamp(human["annotatedAt"], "judgment.humanProvenance.annotatedAt")
    _enum(
        human["verificationStatus"],
        {"UNVERIFIED", "VERIFIED", "REJECTED"},
        "judgment.humanProvenance.verificationStatus",
    )


def _validate_quality_result(judgment: dict[str, Any], evidence_count: int) -> None:
    if judgment["noCheckableClaimRationale"] is not None:
        _fail("sequential_fit judgment.noCheckableClaimRationale must be null")
    if judgment["verdict"] is not None:
        _fail("sequential_fit judgment.verdict must be null")
    if judgment["status"] == "NOT_APPLICABLE":
        _fail("sequential_fit does not allow NOT_APPLICABLE; use ABSTAIN for missing context")
    if judgment["status"] != "COMPLETED":
        if any(
            judgment[field] is not None
            for field in ("acceptability", "gradeStatus", "score")
        ):
            _fail("non-completed sequential_fit judgment cannot have a grade")
        return
    acceptability = _enum(
        judgment["acceptability"],
        {"BAD", "ACCEPTABLE", "ABSTAIN"},
        "judgment.acceptability",
    )
    grade_status = _enum(
        judgment["gradeStatus"], {"RESOLVED", "UNRESOLVED"}, "judgment.gradeStatus"
    )
    score = judgment["score"]
    valid = (
        (
            acceptability == "BAD"
            and grade_status == "RESOLVED"
            and score == 1
            and _valid_grade(score)
        )
        or (
            acceptability == "ACCEPTABLE"
            and grade_status == "RESOLVED"
            and score in {2, 3}
            and _valid_grade(score)
        )
        or (
            acceptability == "ACCEPTABLE"
            and grade_status == "UNRESOLVED"
            and score is None
        )
        or (acceptability == "ABSTAIN" and grade_status == "UNRESOLVED" and score is None)
    )
    if not valid:
        _fail("judgment score/acceptability/gradeStatus combination is invalid")
    if acceptability == "BAD" and judgment["severity"] == "NONE":
        _fail("BAD judgment.severity must identify a non-NONE impact")
    if acceptability != "BAD" and judgment["severity"] != "NONE":
        _fail("ACCEPTABLE and ABSTAIN judgment.severity must be NONE")
    if (acceptability == "BAD" or score == 3) and evidence_count == 0:
        _fail("BAD and GOOD(score=3) judgments require meaningful evidence")


def _validate_claim_judgments(
    judgment: dict[str, Any],
    item: dict[str, Any],
    snapshot_id: str,
    sources: Mapping[str, dict[str, Any]],
) -> tuple[int, int]:
    snapshot = item["snapshot"]
    output_text = sources[snapshot["committedOutputSourceId"]]["text"]
    raw_claims = _list(judgment["claimJudgments"], "judgment.claimJudgments")
    seen: set[str] = set()
    verdicts: dict[str, str] = {}
    not_checkable_count = 0
    known_corrections = {item["correctionId"] for item in snapshot["corrections"]}
    for index, raw in enumerate(raw_claims):
        path = f"judgment.claimJudgments[{index}]"
        claim = _mapping(raw, path)
        _closed(
            claim,
            {
                "claimId",
                "text",
                "start",
                "end",
                "claimType",
                "checkability",
                "verdict",
                "reasonCode",
                "evidenceRefs",
                "correctionRefs",
            },
            path,
        )
        claim_id = _text(claim["claimId"], f"{path}.claimId")
        assert claim_id is not None
        if claim_id in seen:
            _fail(f"{path}.claimId must be unique")
        seen.add(claim_id)
        start, end = claim["start"], claim["end"]
        if any(isinstance(value, bool) or not isinstance(value, int) for value in (start, end)):
            _fail(f"{path} span must use integer offsets")
        if not 0 <= start < end <= len(output_text) or output_text[start:end] != claim["text"]:
            _fail(f"{path}.text must equal the exact committed output span")
        _enum(
            claim["claimType"],
            {"PROTECTED_FACT", "SHARED_MEMORY", "OPEN_WORLD_DETAIL", "OTHER"},
            f"{path}.claimType",
        )
        checkability = _enum(
            claim["checkability"],
            {"CHECKABLE", "NOT_CHECKABLE"},
            f"{path}.checkability",
        )
        if checkability == "CHECKABLE":
            verdict = _enum(
                claim["verdict"], {"PASS", "FAIL", "ABSTAIN"}, f"{path}.verdict"
            )
            verdicts[claim_id] = verdict
        else:
            not_checkable_count += 1
            if claim["verdict"] is not None:
                _fail(f"{path}.verdict must be null for NOT_CHECKABLE claims")
            verdict = None
        _text(claim["reasonCode"], f"{path}.reasonCode")
        evidence = _validate_evidence_list(
            claim["evidenceRefs"],
            f"{path}.evidenceRefs",
            snapshot_id,
            snapshot,
            sources,
        )
        corrections = _string_list(claim["correctionRefs"], f"{path}.correctionRefs")
        if any(ref not in known_corrections for ref in corrections):
            _fail(f"{path}.correctionRefs references an unknown correction")
        if verdict == "FAIL" and not evidence:
            _fail(f"{path} FAIL requires meaningful evidence")
    unresolved = set(
        _string_list(judgment["unresolvedClaimIds"], "judgment.unresolvedClaimIds")
    )
    expected_unresolved = {
        claim_id for claim_id, verdict in verdicts.items() if verdict == "ABSTAIN"
    }
    if unresolved != expected_unresolved:
        _fail("judgment.unresolvedClaimIds must equal ABSTAIN claim IDs")
    if verdicts:
        aggregate = (
            "FAIL"
            if "FAIL" in verdicts.values()
            else "ABSTAIN"
            if "ABSTAIN" in verdicts.values()
            else "PASS"
        )
        if judgment["verdict"] is not None and judgment["verdict"] != aggregate:
            _fail(f"judgment aggregate verdict must be {aggregate}")
    return len(verdicts), not_checkable_count


def _validate_fact_result(
    judgment: dict[str, Any],
    item: dict[str, Any],
    snapshot_id: str,
    sources: Mapping[str, dict[str, Any]],
) -> None:
    if any(judgment[field] is not None for field in ("acceptability", "gradeStatus", "score")):
        _fail("fact_memory_consistency does not use quality grade fields")
    if judgment["status"] == "NOT_APPLICABLE":
        if judgment["reasonCode"] != "NO_CHECKABLE_CLAIM":
            _fail("NOT_APPLICABLE requires reasonCode NO_CHECKABLE_CLAIM")
        if judgment["verdict"] is not None:
            _fail("NOT_APPLICABLE cannot contain a verdict")
        rationale = _text(
            judgment["noCheckableClaimRationale"],
            "judgment.noCheckableClaimRationale",
        )
        assert rationale is not None
        checkable_count, _ = _validate_claim_judgments(
            judgment, item, snapshot_id, sources
        )
        if checkable_count:
            _fail("NOT_APPLICABLE cannot contain a checkable claim judgment")
        if judgment["unresolvedClaimIds"]:
            _fail("NOT_APPLICABLE judgment.unresolvedClaimIds must be empty")
        return
    if judgment["status"] != "COMPLETED":
        if judgment["verdict"] is not None or judgment["claimJudgments"]:
            _fail("non-completed fact judgment cannot contain semantic verdicts")
        if judgment["noCheckableClaimRationale"] is not None:
            _fail("non-applicability rationale is allowed only for NOT_APPLICABLE")
        if judgment["unresolvedClaimIds"]:
            _fail("ERROR/PENDING judgment.unresolvedClaimIds must be empty")
        return
    if judgment["noCheckableClaimRationale"] is not None:
        _fail("completed fact judgment.noCheckableClaimRationale must be null")
    _enum(judgment["verdict"], {"PASS", "FAIL", "ABSTAIN"}, "judgment.verdict")
    checkable_count, _ = _validate_claim_judgments(judgment, item, snapshot_id, sources)
    if checkable_count == 0:
        _fail("completed fact judgment requires at least one checkable claim judgment")
    if judgment["verdict"] == "FAIL" and judgment["severity"] == "NONE":
        _fail("FAIL judgment.severity must identify a non-NONE impact")
    if judgment["verdict"] != "FAIL" and judgment["severity"] != "NONE":
        _fail("PASS and ABSTAIN judgment.severity must be NONE")


def validate_judgment(document: object, item: object) -> dict[str, Any]:
    """Validate a judgment against one already frozen evaluation item.

    This verifies referential and status consistency, not semantic correctness.
    """

    normalized_item = validate_evaluation_item(item)
    judgment = copy.deepcopy(_mapping(document, "judgment"))
    _closed(judgment, _JUDGMENT_KEYS, "judgment")
    if judgment["schemaVersion"] != EVALUATION_JUDGMENT_SCHEMA_VERSION:
        _fail(f"judgment.schemaVersion must be {EVALUATION_JUDGMENT_SCHEMA_VERSION}")
    _verify_identity(judgment, "judgmentId", "judgment")
    for field in ("attemptId", "judgeSpecId", "reasonCode"):
        _text(judgment[field], f"judgment.{field}")
    _timestamp(judgment["recordedAt"], "judgment.recordedAt")
    _enum(
        judgment["origin"],
        {"LLM", "HUMAN", "SYNTHETIC", "ASSISTANT_PROPOSED"},
        "judgment.origin",
    )
    _enum(
        judgment["status"],
        {"COMPLETED", "NOT_APPLICABLE", "ERROR", "PENDING"},
        "judgment.status",
    )
    _enum(judgment["severity"], {"NONE", "MINOR", "MAJOR", "CRITICAL"}, "judgment.severity")
    _string_list(judgment["eventIds"], "judgment.eventIds")
    _text(judgment["adjudicationRecordId"], "judgment.adjudicationRecordId", nullable=True)
    for field in ("itemId", "unit", "dimension", "evidenceView", "rubricVersion"):
        if judgment[field] != normalized_item[field]:
            _fail(f"judgment.{field} must match item.{field}")
    snapshot = normalized_item["snapshot"]
    snapshot_id = snapshot["snapshotId"]
    if judgment["snapshotId"] != snapshot_id:
        _fail("judgment.snapshotId must match item.snapshot.snapshotId")
    sources = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    output = sources[snapshot["committedOutputSourceId"]]
    if judgment["outputSha256"] != output["contentSha256"]:
        _fail("judgment.outputSha256 must match committed output contentSha256")
    output_refs = _validate_evidence_list(
        judgment["outputEvidenceRefs"],
        "judgment.outputEvidenceRefs",
        snapshot_id,
        snapshot,
        sources,
    )
    context_refs = _validate_evidence_list(
        judgment["contextEvidenceRefs"],
        "judgment.contextEvidenceRefs",
        snapshot_id,
        snapshot,
        sources,
    )
    if any(ref["kind"] != "OUTPUT_QUOTE" for ref in output_refs):
        _fail("judgment.outputEvidenceRefs accepts only OUTPUT_QUOTE references")
    if any(ref["kind"] == "OUTPUT_QUOTE" for ref in context_refs):
        _fail("judgment.contextEvidenceRefs cannot contain OUTPUT_QUOTE references")
    _validate_human_provenance(judgment)
    evidence_count = len(output_refs) + len(context_refs)
    if normalized_item["dimension"] == "sequential_fit":
        if judgment["claimJudgments"] or judgment["unresolvedClaimIds"]:
            _fail("sequential_fit does not use claim judgment fields")
        _validate_quality_result(judgment, evidence_count)
    else:
        _validate_fact_result(judgment, normalized_item, snapshot_id, sources)
    if judgment["status"] != "COMPLETED" and judgment["severity"] != "NONE":
        _fail("non-completed judgments must have severity NONE")
    return judgment


__all__ = [
    "EVALUATION_ITEM_SCHEMA_VERSION",
    "EVALUATION_ITEM_SCHEMA_VERSION_V2",
    "EVALUATION_JUDGMENT_SCHEMA_VERSION",
    "EVIDENCE_REFERENCE_ALLOWLIST",
    "EvaluationContractError",
    "SUPPORTED_DIMENSIONS",
    "TURN_RUBRIC_VERSION",
    "canonical_sha256",
    "identify_evaluation_item",
    "identify_judgment",
    "sha256_text",
    "validate_evaluation_item",
    "validate_judgment",
]

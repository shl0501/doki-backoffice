"""Shared PRODUCT_RESPONSE evidence graph for Judge and HUMAN comparison."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from relationship_quest_eval.evaluation_contract import validate_evaluation_item


class ProductResponseViewError(ValueError):
    """Raised when judgment evidence is outside the frozen product-response view."""


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def build_product_response_snapshot(item: object) -> dict[str, Any]:
    """Return the semantic snapshot available when the product response committed.

    This validates the item and projects its archival snapshot. It does not infer
    labels or authenticate sources.
    """

    snapshot = validate_evaluation_item(item)["snapshot"]
    source_by_id = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    output = source_by_id[snapshot["committedOutputSourceId"]]
    output_time = _timestamp(output["occurredAt"])
    allowed_source_types = {
        "PROTECTED_FACT",
        "TRANSCRIPT_TURN",
        "CURRENT_USER_INPUT",
        "COMMITTED_OUTPUT",
        "CONTEXT_COVERAGE",
    }
    eligible_source_ids = {
        source["sourceId"]
        for source in snapshot["sourceRecords"]
        if source["sourceType"] in allowed_source_types
        and source["sequence"] <= output["sequence"]
        and _timestamp(source["occurredAt"]) <= output_time
    }
    protected_facts = [
        copy.deepcopy(record)
        for record in snapshot["protectedFacts"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
        and _timestamp(record["validFrom"]) <= output_time
    ]
    open_world_details = [
        copy.deepcopy(record)
        for record in snapshot["openWorldDetails"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
    ]
    retained_targets = {
        *(record["factId"] for record in protected_facts),
        *(record["detailId"] for record in open_world_details),
    }
    corrections = [
        copy.deepcopy(record)
        for record in snapshot["corrections"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
        and set(record["targetRefs"]) <= retained_targets
        and _timestamp(record["occurredAt"]) <= output_time
    ]
    required_source_ids = {
        *snapshot["responseContextSourceRefs"],
        snapshot["currentUserInputSourceId"],
        snapshot["committedOutputSourceId"],
    }
    for collection in (protected_facts, open_world_details, corrections):
        for record in collection:
            required_source_ids.update(record["evidenceSourceRefs"])
    coverage_source = snapshot["contextCoverage"]["sourceRef"]
    if coverage_source in eligible_source_ids:
        required_source_ids.add(coverage_source)
    permitted_source_ids = required_source_ids & eligible_source_ids
    sources = []
    for source in snapshot["sourceRecords"]:
        if source["sourceId"] not in permitted_source_ids:
            continue
        serialized_source = {
            key: copy.deepcopy(source[key])
            for key in (
                "sourceId",
                "sourceType",
                "speaker",
                "occurredAt",
                "sequence",
                "text",
            )
        }
        if "commitStatus" in source:
            serialized_source["commitStatus"] = source["commitStatus"]
        sources.append(serialized_source)
    context_coverage = copy.deepcopy(snapshot["contextCoverage"])
    if context_coverage["sourceRef"] not in permitted_source_ids:
        context_coverage["sourceRef"] = None
    return {
        "asOfTime": snapshot["asOfTime"],
        "sourceRecords": sources,
        "currentUserInputSourceId": snapshot["currentUserInputSourceId"],
        "committedOutputSourceId": snapshot["committedOutputSourceId"],
        "responseContextSourceRefs": [
            source_id
            for source_id in snapshot["responseContextSourceRefs"]
            if source_id in permitted_source_ids
        ],
        "protectedFacts": protected_facts,
        "openWorldDetails": open_world_details,
        "corrections": corrections,
        "contextCoverage": context_coverage,
    }


def validate_product_response_evidence(
    judgment: Mapping[str, Any], product_response_snapshot: Mapping[str, Any]
) -> None:
    """Require every judgment citation to belong to the shared semantic graph."""

    source_ids = {
        record["sourceId"] for record in product_response_snapshot["sourceRecords"]
    }
    structured_record_ids = {
        "PROTECTED_FACT": {
            record["factId"] for record in product_response_snapshot["protectedFacts"]
        },
        "CORRECTION_RECORD": {
            record["correctionId"]
            for record in product_response_snapshot["corrections"]
        },
        "COVERAGE_RECORD": (
            {"contextCoverage"}
            if product_response_snapshot["contextCoverage"]["sourceRef"] in source_ids
            else set()
        ),
    }
    correction_ids = structured_record_ids["CORRECTION_RECORD"]

    def validate_evidence(references: object, path: str) -> None:
        if not isinstance(references, list):
            return
        for index, reference in enumerate(references):
            if not isinstance(reference, Mapping):
                continue
            source_id = reference.get("sourceId")
            if not isinstance(source_id, str) or source_id not in source_ids:
                raise ProductResponseViewError(
                    f"{path}[{index}].sourceId is absent from the product-response view"
                )
            kind = reference.get("kind")
            if isinstance(kind, str) and kind in structured_record_ids:
                record_id = reference.get("recordId")
                if (
                    not isinstance(record_id, str)
                    or record_id not in structured_record_ids[kind]
                ):
                    raise ProductResponseViewError(
                        f"{path}[{index}].recordId is absent from the product-response view"
                    )

    validate_evidence(judgment.get("outputEvidenceRefs"), "outputEvidenceRefs")
    validate_evidence(judgment.get("contextEvidenceRefs"), "contextEvidenceRefs")
    claims = judgment.get("claimJudgments")
    if not isinstance(claims, list):
        return
    for claim_index, claim in enumerate(claims):
        if not isinstance(claim, Mapping):
            continue
        validate_evidence(
            claim.get("evidenceRefs"), f"claimJudgments[{claim_index}].evidenceRefs"
        )
        corrections = claim.get("correctionRefs")
        if not isinstance(corrections, list):
            continue
        for correction_index, correction_id in enumerate(corrections):
            if not isinstance(correction_id, str) or correction_id not in correction_ids:
                raise ProductResponseViewError(
                    "claimJudgments"
                    f"[{claim_index}].correctionRefs[{correction_index}]"
                    " is absent from the product-response view"
                )


__all__ = [
    "ProductResponseViewError",
    "build_product_response_snapshot",
    "validate_product_response_evidence",
]

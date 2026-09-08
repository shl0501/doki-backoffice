from __future__ import annotations

import copy
import json
from pathlib import Path

from relationship_quest_eval.evaluation_contract import (
    canonical_sha256,
    identify_evaluation_item,
    identify_judgment,
    sha256_text,
)

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "evaluation"


def frozen_item(
    index: int,
    *,
    dimension: str = "sequential_fit",
    origin: str = "SYNTHETIC",
    group_id: str | None = "family-1",
    stratum: str | None = "BOUNDARY",
) -> dict[str, object]:
    document = json.loads((FIXTURE_ROOT / "turn-item-v1.json").read_text(encoding="utf-8"))
    document["origin"] = origin
    document["dimension"] = dimension
    document["grouping"] = {
        "groupId": group_id,
        "memberIndex": index,
        "conversationLengthTurns": index + 1,
    }
    document["split"]["samplingPolicyId"] = "sampling-v1" if stratum else None
    document["split"]["samplingPolicyVersion"] = "1" if stratum else None
    document["split"]["samplingStratum"] = stratum
    snapshot = document["snapshot"]
    for source in snapshot["sourceRecords"]:
        source["contentSha256"] = sha256_text(source["text"])
    return identify_evaluation_item(document)


def judgment(
    item: dict[str, object],
    *,
    attempt_id: str,
    origin: str = "SYNTHETIC",
    acceptability: str = "ACCEPTABLE",
    score: int | None = 2,
    reviewer: str | None = None,
    source_record_id: str | None = None,
    source_revision: str = "1",
    adjudication_record_id: str | None = None,
) -> dict[str, object]:
    document = json.loads(
        (FIXTURE_ROOT / "sequential-acceptable-unresolved-v1.json").read_text(
            encoding="utf-8"
        )
    )
    snapshot = item["snapshot"]
    sources = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    grade_status = "UNRESOLVED" if score is None else "RESOLVED"
    document.update(
        {
            "attemptId": attempt_id,
            "recordedAt": f"2026-09-09T00:{10 + int(attempt_id[-1], 36) % 40:02d}:00Z",
            "itemId": item["itemId"],
            "snapshotId": snapshot["snapshotId"],
            "dimension": item["dimension"],
            "outputSha256": sources[snapshot["committedOutputSourceId"]]["contentSha256"],
            "judgeSpecId": "synthetic-judge-spec-v1",
            "origin": origin,
            "acceptability": acceptability,
            "gradeStatus": grade_status,
            "score": score,
            "reasonCode": f"TEST_{acceptability}",
            "severity": "MAJOR" if acceptability == "BAD" else "NONE",
            "adjudicationRecordId": adjudication_record_id,
        }
    )
    for reference in document["outputEvidenceRefs"] + document["contextEvidenceRefs"]:
        reference["snapshotId"] = snapshot["snapshotId"]
    if origin == "HUMAN":
        assert reviewer and source_record_id
        document["humanProvenance"] = {
            "reviewerRef": reviewer,
            "annotatedAt": "2026-09-09T00:05:00Z",
            "sourceSystem": "annotation-store",
            "sourceRecordId": source_record_id,
            "sourceRevision": source_revision,
            "verificationStatus": "VERIFIED",
        }
    else:
        document["humanProvenance"] = None
    return identify_judgment(document)


def fact_judgment(
    item: dict[str, object],
    *,
    attempt_id: str,
    origin: str = "SYNTHETIC",
    verdict: str = "PASS",
    reviewer: str | None = None,
    source_record_id: str | None = None,
) -> dict[str, object]:
    document = judgment(
        item,
        attempt_id=attempt_id,
        origin=origin,
        reviewer=reviewer,
        source_record_id=source_record_id,
    )
    document.update(
        {
            "verdict": verdict,
            "acceptability": None,
            "gradeStatus": None,
            "score": None,
            "reasonCode": f"FACT_{verdict}",
            "severity": "MAJOR" if verdict == "FAIL" else "NONE",
            "claimJudgments": [
                {
                    "claimId": "claim-1",
                    "text": "나는 땅콩 케이크를 먹었지",
                    "start": 6,
                    "end": 20,
                    "claimType": "PROTECTED_FACT",
                    "checkability": "CHECKABLE",
                    "verdict": verdict,
                    "reasonCode": f"CLAIM_{verdict}",
                    "evidenceRefs": document["outputEvidenceRefs"]
                    + document["contextEvidenceRefs"],
                    "correctionRefs": ["correction-1"],
                }
            ],
            "unresolvedClaimIds": ["claim-1"] if verdict == "ABSTAIN" else [],
            "noCheckableClaimRationale": None,
        }
    )
    return identify_judgment(document)


def not_applicable_fact_judgment(
    item: dict[str, object], *, attempt_id: str
) -> dict[str, object]:
    document = fact_judgment(item, attempt_id=attempt_id)
    document.update(
        {
            "status": "NOT_APPLICABLE",
            "verdict": None,
            "reasonCode": "NO_CHECKABLE_CLAIM",
            "severity": "NONE",
            "claimJudgments": [],
            "unresolvedClaimIds": [],
            "noCheckableClaimRationale": "No checkable claim in this test outcome.",
            "outputEvidenceRefs": [],
            "contextEvidenceRefs": [],
        }
    )
    return identify_judgment(document)


def trusted_entry(
    record: dict[str, object], *, role: str = "INDEPENDENT"
) -> dict[str, object]:
    provenance = record["humanProvenance"]
    return {
        "judgmentId": record["judgmentId"],
        "sourceSystem": provenance["sourceSystem"],
        "sourceRecordId": provenance["sourceRecordId"],
        "sourceRevision": provenance["sourceRevision"],
        "itemId": record["itemId"],
        "snapshotId": record["snapshotId"],
        "rubricVersion": record["rubricVersion"],
        "recordRole": role,
    }


def qualification_digest(qualification: dict[str, object]) -> str:
    return canonical_sha256(copy.deepcopy(qualification))

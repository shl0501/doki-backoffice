from __future__ import annotations

import copy
import json
import math
from importlib.resources import files
from pathlib import Path

import pytest

from relationship_quest_eval.evaluation_contract import (
    EVALUATION_ITEM_SCHEMA_VERSION,
    EVALUATION_ITEM_SCHEMA_VERSION_V2,
    EVALUATION_JUDGMENT_SCHEMA_VERSION,
    EVIDENCE_REFERENCE_ALLOWLIST,
    EvaluationContractError,
    canonical_sha256,
    identify_evaluation_item,
    identify_judgment,
    sha256_text,
    validate_evaluation_item,
    validate_judgment,
)

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "evaluation"


def _load(name: str) -> dict[str, object]:
    return json.loads((FIXTURE_ROOT / name).read_text(encoding="utf-8"))


def _item(*, dimension: str = "fact_memory_consistency") -> dict[str, object]:
    document = _load("turn-item-v1.json")
    document["dimension"] = dimension
    snapshot = document["snapshot"]
    assert isinstance(snapshot, dict)
    for source in snapshot["sourceRecords"]:
        source["contentSha256"] = sha256_text(source["text"])
    return identify_evaluation_item(document)


def _judgment(item: dict[str, object]) -> dict[str, object]:
    document = _load("sequential-acceptable-unresolved-v1.json")
    snapshot = item["snapshot"]
    assert isinstance(snapshot, dict)
    sources = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    document.update(
        {
            "itemId": item["itemId"],
            "snapshotId": snapshot["snapshotId"],
            "dimension": item["dimension"],
            "outputSha256": sources[snapshot["committedOutputSourceId"]]["contentSha256"],
        }
    )
    for reference in document["outputEvidenceRefs"] + document["contextEvidenceRefs"]:
        reference["snapshotId"] = snapshot["snapshotId"]
    return identify_judgment(document)


def _fact_judgment(item: dict[str, object], verdict: str) -> dict[str, object]:
    document = _judgment(item)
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


def _item_with_structured_sources(*, dimension: str = "sequential_fit") -> dict[str, object]:
    document = _item(dimension=dimension)
    snapshot = document["snapshot"]
    sources = snapshot["sourceRecords"]
    output = sources.pop()
    additions = [
        {
            "sourceId": "unrelated-fact-source",
            "sourceType": "PROTECTED_FACT",
            "speaker": "PRODUCT",
            "occurredAt": "2026-09-09T00:00:00Z",
            "text": "관련 없는 보호 사실",
        },
        {
            "sourceId": "unrelated-transcript-source",
            "sourceType": "TRANSCRIPT_TURN",
            "speaker": "CHARACTER",
            "occurredAt": "2026-09-09T00:00:01Z",
            "text": "관련 없는 정정 근거",
        },
        {
            "sourceId": "receipt-1",
            "sourceType": "GENERATION_RECEIPT",
            "speaker": "SYSTEM",
            "occurredAt": "2026-09-09T00:00:02Z",
            "text": "selected receipt",
        },
        {
            "sourceId": "receipt-2",
            "sourceType": "GENERATION_RECEIPT",
            "speaker": "SYSTEM",
            "occurredAt": "2026-09-09T00:00:02Z",
            "text": "unrelated receipt",
        },
        {
            "sourceId": "coverage-1",
            "sourceType": "CONTEXT_COVERAGE",
            "speaker": "SYSTEM",
            "occurredAt": "2026-09-09T00:00:02Z",
            "text": "selected coverage receipt",
        },
        {
            "sourceId": "coverage-2",
            "sourceType": "CONTEXT_COVERAGE",
            "speaker": "SYSTEM",
            "occurredAt": "2026-09-09T00:00:02Z",
            "text": "unrelated coverage receipt",
        },
    ]
    sources.extend(additions)
    sources.append(output)
    sources.sort(key=lambda source: source["occurredAt"])
    for sequence, source in enumerate(sources):
        source["sequence"] = sequence
        source["contentSha256"] = sha256_text(source["text"])
    snapshot["generationContext"] = {
        "status": "CONTEXT_PRESENT",
        "receiptSourceRef": "receipt-1",
        "promptHash": None,
        "modelRef": None,
    }
    snapshot["contextCoverage"]["sourceRef"] = "coverage-1"
    return identify_evaluation_item(document)


def test_canonical_identity_is_stable_across_key_order_and_detached() -> None:
    left = {"한글": [1, {"b": True, "a": None}]}
    right = {"한글": [1, {"a": None, "b": True}]}

    assert canonical_sha256(left) == canonical_sha256(right)
    assert canonical_sha256(left) == (
        "4b3f897b150c079c0d78ed9dacd3992110f13ab1fa98b89e2bb427a1ee491458"
    )


def test_item_validation_preserves_snapshot_diagnostics_and_returns_detached_copy() -> None:
    original = _item()

    normalized = validate_evaluation_item(original)
    original["snapshot"]["protectedFacts"][0]["value"] = "mutated"

    snapshot = normalized["snapshot"]
    assert normalized["schemaVersion"] == EVALUATION_ITEM_SCHEMA_VERSION
    assert snapshot["protectedFacts"][0]["value"] == "peanut"
    assert snapshot["openWorldDetails"][0]["status"] == "UNSPECIFIED"
    assert snapshot["corrections"][0]["authority"] == "USER_SELF_REPORT"
    assert snapshot["contextCoverage"]["completeness"] == "PARTIAL"
    assert snapshot["contextCoverage"]["omittedRanges"][0]["reason"]
    assert snapshot["generationContext"] == {
        "status": "UNKNOWN",
        "receiptSourceRef": None,
        "promptHash": None,
        "modelRef": None,
    }
    assert snapshot["sourceRecords"][-1]["text"] == "응, 그때 나는 땅콩 케이크를 먹었지."
    assert normalized is not original


@pytest.mark.parametrize("required", [True, False, None])
def test_v2_item_binds_declared_factual_response_opportunity(
    required: bool | None,
) -> None:
    original_v1 = _item()
    assert original_v1["itemId"] == (
        "sha256:20ae13603addc912fa9233faa314d2d852a4d66954c74a897c91d2b07360c588"
    )
    assert original_v1["snapshot"]["snapshotId"] == (
        "sha256:8003a0aa83d7be9b712f3e6ecda3803977c37ebe6d2d95a6c22e233ea397770b"
    )
    v2 = copy.deepcopy(original_v1)
    v2["schemaVersion"] = EVALUATION_ITEM_SCHEMA_VERSION_V2
    v2["factualResponseRequired"] = required
    v2 = identify_evaluation_item(v2)

    normalized = validate_evaluation_item(v2)

    assert normalized["factualResponseRequired"] is required
    assert normalized["itemId"] != original_v1["itemId"]
    assert "factualResponseRequired" not in validate_evaluation_item(original_v1)


def test_v1_rejects_backfilled_factual_response_opportunity() -> None:
    item = _item()
    item["factualResponseRequired"] = True

    with pytest.raises(EvaluationContractError, match="unknown fields"):
        validate_evaluation_item(identify_evaluation_item(item))

    v2 = _item()
    v2["schemaVersion"] = EVALUATION_ITEM_SCHEMA_VERSION_V2
    v2["factualResponseRequired"] = 1
    with pytest.raises(EvaluationContractError, match="boolean or null"):
        validate_evaluation_item(identify_evaluation_item(v2))


def test_reporting_strata_are_explicit_nullable_preserved_and_identity_bound() -> None:
    document = _item()
    assert document["subjectRefs"] is None

    normalized = validate_evaluation_item(document)

    assert normalized["productScope"] == {
        "product": "RELATIONSHIP_QUEST_CHAT",
        "surface": None,
        "releaseRef": None,
        "targetCharacterRef": None,
        "characterContractVersion": None,
        "relationshipStage": None,
        "relationshipContractVersion": None,
        "productContractVersion": None,
    }
    assert normalized["grouping"]["conversationLengthTurns"] == 2
    assert normalized["split"]["samplingPolicyId"] is None
    assert normalized["split"]["samplingStratum"] == "UNKNOWN"

    document["productScope"]["targetCharacterRef"] = "character:synthetic-seoyun"
    with pytest.raises(EvaluationContractError, match="itemId"):
        validate_evaluation_item(document)

    invalid_length = _item()
    invalid_length["grouping"]["conversationLengthTurns"] = 0
    with pytest.raises(EvaluationContractError, match="conversationLengthTurns"):
        validate_evaluation_item(identify_evaluation_item(invalid_length))


def test_present_remote_subject_is_a_closed_trace_or_observation_union() -> None:
    document = _item()
    document["subjectRefs"] = {
        "system": "LANGFUSE",
        "scope": "OBSERVATION",
        "traceId": "trace-1",
        "observationId": None,
    }

    with pytest.raises(EvaluationContractError, match="observationId"):
        validate_evaluation_item(identify_evaluation_item(document))

    document["subjectRefs"]["observationId"] = "observation-1"
    assert validate_evaluation_item(identify_evaluation_item(document))["subjectRefs"] == {
        "system": "LANGFUSE",
        "scope": "OBSERVATION",
        "traceId": "trace-1",
        "observationId": "observation-1",
    }


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda value: value["snapshot"]["sourceRecords"][2].update(
                {"speaker": "CHARACTER"}
            ),
            "CURRENT_USER_INPUT.*USER",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"][3].update({"speaker": "USER"}),
            "COMMITTED_OUTPUT.*CHARACTER",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"][1].update(
                {"speaker": "PRODUCT"}
            ),
            "TRANSCRIPT_TURN.*USER.*CHARACTER",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"][2].update(
                {"occurredAt": "2026-09-09T00:00:04Z"}
            ),
            "current user input.*time",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"][1].update(
                {"occurredAt": "2026-09-09T00:00:04Z"}
            ),
            "response context.*time",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"][1].update(
                {"occurredAt": "2026-09-09T00:00:02.500000Z"}
            ),
            "sourceRecords.*chronological",
        ),
        (
            lambda value: value["snapshot"].update({"asOfTime": "2026-09-09T00:00:02Z"}),
            "asOfTime",
        ),
        (
            lambda value: value["snapshot"]["contextCoverage"].update(
                {"asOfTime": "2026-09-09T00:00:04Z"}
            ),
            "asOfTime.*match",
        ),
    ],
)
def test_snapshot_rejects_role_chronology_and_as_of_contradictions(mutate, message: str) -> None:
    document = _item()
    mutate(document)

    with pytest.raises(EvaluationContractError, match=message):
        validate_evaluation_item(identify_evaluation_item(document))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value.update({"unit": "SESSION"}), "unit"),
        (lambda value: value.update({"dimension": "spoken_naturalness"}), "dimension"),
        (
            lambda value: value["snapshot"]["sourceRecords"][-1].update(
                {"contentSha256": "0" * 64}
            ),
            "contentSha256",
        ),
        (
            lambda value: value["snapshot"]["sourceRecords"].append(
                {
                    "sourceId": "future-user",
                    "sourceType": "TRANSCRIPT_TURN",
                    "speaker": "USER",
                    "occurredAt": "2026-09-09T00:00:04Z",
                    "sequence": 4,
                    "text": "future reaction",
                    "contentSha256": sha256_text("future reaction"),
                }
            ),
            "future user",
        ),
    ],
)
def test_item_rejects_wrong_scope_digest_or_future_user_evidence(mutate, message: str) -> None:
    document = _item()
    mutate(document)
    document = identify_evaluation_item(document)

    with pytest.raises(EvaluationContractError, match=message):
        validate_evaluation_item(document)


def test_item_identity_rejects_tampering_and_unknown_refs_remain_explicit() -> None:
    document = _item()
    document["productScope"]["surface"] = "changed-after-id"

    with pytest.raises(EvaluationContractError, match="itemId"):
        validate_evaluation_item(document)

    normalized = validate_evaluation_item(_item())
    generation = normalized["snapshot"]["generationContext"]
    assert generation["status"] == "UNKNOWN"
    assert generation["promptHash"] is None
    assert generation["modelRef"] is None


def test_sequential_fit_preserves_acceptable_unresolved_grade() -> None:
    item = _item(dimension="sequential_fit")

    normalized = validate_judgment(_judgment(item), item)

    assert normalized["schemaVersion"] == EVALUATION_JUDGMENT_SCHEMA_VERSION
    assert normalized["acceptability"] == "ACCEPTABLE"
    assert normalized["gradeStatus"] == "UNRESOLVED"
    assert normalized["score"] is None


@pytest.mark.parametrize(
    ("acceptability", "grade_status", "score"),
    [
        ("ABSTAIN", "UNRESOLVED", 2),
        ("ACCEPTABLE", "RESOLVED", 1),
        ("BAD", "RESOLVED", True),
        ("ACCEPTABLE", "RESOLVED", 2.5),
        ("ACCEPTABLE", "RESOLVED", float("nan")),
        ("ACCEPTABLE", "RESOLVED", float("inf")),
    ],
)
def test_sequential_fit_rejects_invalid_acceptability_grade_combinations(
    acceptability: str, grade_status: str, score: object
) -> None:
    item = _item(dimension="sequential_fit")
    document = _judgment(item)
    document.update(
        {
            "acceptability": acceptability,
            "gradeStatus": grade_status,
            "score": score,
        }
    )
    if isinstance(score, float) and not math.isfinite(score):
        expected = "canonical JSON"
    else:
        document = identify_judgment(document)
        expected = "score|gradeStatus"

    with pytest.raises(EvaluationContractError, match=expected):
        validate_judgment(document, item)


def test_judgment_rejects_cross_snapshot_quote_and_wrong_output_digest() -> None:
    item = _item(dimension="sequential_fit")
    wrong_snapshot = _judgment(item)
    wrong_snapshot["outputEvidenceRefs"][0]["snapshotId"] = "sha256:" + "0" * 64
    wrong_snapshot = identify_judgment(wrong_snapshot)

    with pytest.raises(EvaluationContractError, match="snapshotId"):
        validate_judgment(wrong_snapshot, item)

    wrong_output = _judgment(item)
    wrong_output["outputSha256"] = "0" * 64
    wrong_output = identify_judgment(wrong_output)
    with pytest.raises(EvaluationContractError, match="outputSha256"):
        validate_judgment(wrong_output, item)


def test_quote_must_be_exact_span_and_kind_must_match_source_type() -> None:
    item = _item(dimension="sequential_fit")
    wrong_span = _judgment(item)
    wrong_span["outputEvidenceRefs"][0]["quote"] = "not in source"
    wrong_span = identify_judgment(wrong_span)
    with pytest.raises(EvaluationContractError, match="exact source span"):
        validate_judgment(wrong_span, item)

    wrong_kind = _judgment(item)
    wrong_kind["contextEvidenceRefs"][0]["kind"] = "PROTECTED_FACT"
    wrong_kind = identify_judgment(wrong_kind)
    with pytest.raises(EvaluationContractError, match="sourceType"):
        validate_judgment(wrong_kind, item)

    assert EVIDENCE_REFERENCE_ALLOWLIST["OUTPUT_QUOTE"] == frozenset({"COMMITTED_OUTPUT"})


@pytest.mark.parametrize(
    ("kind", "record_id", "source_id", "quote"),
    [
        ("PROTECTED_FACT", "fact-1", "unrelated-fact-source", "관련 없는 보호 사실"),
        (
            "CORRECTION_RECORD",
            "correction-1",
            "unrelated-transcript-source",
            "관련 없는 정정 근거",
        ),
        ("GENERATION_CONTEXT", "generationContext", "receipt-2", "unrelated receipt"),
        (
            "COVERAGE_RECORD",
            "contextCoverage",
            "coverage-2",
            "unrelated coverage receipt",
        ),
    ],
)
def test_structured_evidence_kind_rejects_unrelated_allowed_source(
    kind: str, record_id: str, source_id: str, quote: str
) -> None:
    item = _item_with_structured_sources()
    document = _judgment(item)
    document["contextEvidenceRefs"].append(
        {
            "kind": kind,
            "snapshotId": item["snapshot"]["snapshotId"],
            "sourceId": source_id,
            "recordId": record_id,
            "quote": quote,
            "start": 0,
            "end": len(quote),
        }
    )

    with pytest.raises(EvaluationContractError, match="structured record"):
        validate_judgment(identify_judgment(document), item)


def test_structured_evidence_kind_binds_selected_snapshot_record() -> None:
    item = _item_with_structured_sources()
    document = _judgment(item)
    snapshot_id = item["snapshot"]["snapshotId"]
    document["contextEvidenceRefs"].extend(
        [
            {
                "kind": "PROTECTED_FACT",
                "snapshotId": snapshot_id,
                "sourceId": "fact-source-1",
                "recordId": "fact-1",
                "quote": "서윤은 땅콩 알레르기가 있다.",
                "start": 0,
                "end": 16,
            },
            {
                "kind": "CORRECTION_RECORD",
                "snapshotId": snapshot_id,
                "sourceId": "user-1",
                "recordId": "correction-1",
                "quote": "전에 먹었던 디저트 기억나?",
                "start": 0,
                "end": 15,
            },
            {
                "kind": "GENERATION_CONTEXT",
                "snapshotId": snapshot_id,
                "sourceId": "receipt-1",
                "recordId": "generationContext",
                "quote": "selected receipt",
                "start": 0,
                "end": 16,
            },
            {
                "kind": "COVERAGE_RECORD",
                "snapshotId": snapshot_id,
                "sourceId": "coverage-1",
                "recordId": "contextCoverage",
                "quote": "selected coverage receipt",
                "start": 0,
                "end": 25,
            },
        ]
    )

    normalized = validate_judgment(identify_judgment(document), item)

    assert [ref["recordId"] for ref in normalized["contextEvidenceRefs"][-4:]] == [
        "fact-1",
        "correction-1",
        "generationContext",
        "contextCoverage",
    ]


def test_human_origin_requires_source_provenance_but_verified_field_is_not_authority() -> None:
    item = _item(dimension="sequential_fit")
    document = _judgment(item)
    document["origin"] = "HUMAN"
    document = identify_judgment(document)
    with pytest.raises(EvaluationContractError, match="humanProvenance"):
        validate_judgment(document, item)

    document["humanProvenance"] = {
        "reviewerRef": "reviewer-pseudonym-1",
        "annotatedAt": "2026-09-09T00:10:00Z",
        "sourceSystem": "offline-review-fixture",
        "sourceRecordId": "record-1",
        "sourceRevision": "1",
        "verificationStatus": "VERIFIED",
    }
    normalized = validate_judgment(identify_judgment(document), item)
    assert normalized["humanProvenance"]["verificationStatus"] == "VERIFIED"
    assert "calibrationEligible" not in normalized

    document["calibrationEligible"] = True
    with pytest.raises(EvaluationContractError, match="unknown fields"):
        validate_judgment(identify_judgment(document), item)


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "ABSTAIN"])
def test_fact_aggregate_preserves_claim_level_evidence_and_matches_claims(verdict: str) -> None:
    item = _item()

    normalized = validate_judgment(_fact_judgment(item, verdict), item)

    assert normalized["verdict"] == verdict
    assert normalized["claimJudgments"][0]["claimId"] == "claim-1"
    assert normalized["claimJudgments"][0]["correctionRefs"] == ["correction-1"]
    assert normalized["unresolvedClaimIds"] == (["claim-1"] if verdict == "ABSTAIN" else [])


def test_fact_aggregate_rejects_inconsistent_result_and_na_requires_no_checkable_claims() -> None:
    item = _item()
    inconsistent = _fact_judgment(item, "PASS")
    inconsistent["claimJudgments"][0]["verdict"] = "FAIL"
    inconsistent = identify_judgment(inconsistent)
    with pytest.raises(EvaluationContractError, match="aggregate verdict"):
        validate_judgment(inconsistent, item)

    na = _fact_judgment(item, "PASS")
    na.update(
        {
            "status": "NOT_APPLICABLE",
            "verdict": None,
            "reasonCode": "NO_CHECKABLE_CLAIM",
            "severity": "NONE",
            "outputEvidenceRefs": [],
            "contextEvidenceRefs": [],
            "unresolvedClaimIds": [],
            "noCheckableClaimRationale": "The response contains no factual or memory claim.",
        }
    )
    with pytest.raises(EvaluationContractError, match="claim judgment|checkable claim"):
        validate_judgment(identify_judgment(na), item)

    na["claimJudgments"] = []
    normalized = validate_judgment(identify_judgment(na), item)
    assert normalized["status"] == "NOT_APPLICABLE"
    assert normalized["reasonCode"] == "NO_CHECKABLE_CLAIM"
    assert normalized["noCheckableClaimRationale"]

    omitted = _fact_judgment(item, "PASS")
    omitted["claimJudgments"] = []
    with pytest.raises(EvaluationContractError, match="claim judgment"):
        validate_judgment(identify_judgment(omitted), item)


def test_fact_claim_extraction_is_validated_against_raw_committed_output() -> None:
    item = _item()
    malformed = _fact_judgment(item, "PASS")
    malformed["claimJudgments"][0]["text"] = "text not in output"

    with pytest.raises(EvaluationContractError, match="exact committed output span"):
        validate_judgment(identify_judgment(malformed), item)


def test_bad_fail_and_good_require_meaningful_evidence() -> None:
    sequential = _item(dimension="sequential_fit")
    bad = _judgment(sequential)
    bad.update(
        {"acceptability": "BAD", "gradeStatus": "RESOLVED", "score": 1, "severity": "MAJOR"}
    )
    bad["outputEvidenceRefs"] = []
    bad["contextEvidenceRefs"] = []
    with pytest.raises(EvaluationContractError, match="evidence"):
        validate_judgment(identify_judgment(bad), sequential)

    good = _judgment(sequential)
    good.update({"acceptability": "ACCEPTABLE", "gradeStatus": "RESOLVED", "score": 3})
    good["outputEvidenceRefs"] = []
    good["contextEvidenceRefs"] = []
    with pytest.raises(EvaluationContractError, match="evidence"):
        validate_judgment(identify_judgment(good), sequential)

    fact = _item()
    fail = _fact_judgment(fact, "FAIL")
    fail["claimJudgments"][0]["evidenceRefs"] = []
    with pytest.raises(EvaluationContractError, match="evidence"):
        validate_judgment(identify_judgment(fail), fact)


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (
            lambda: _quality_state(status="NOT_APPLICABLE"),
            "sequential_fit.*NOT_APPLICABLE",
        ),
        (
            lambda: _quality_state(
                acceptability="ACCEPTABLE", grade_status="RESOLVED", score=2, severity="CRITICAL"
            ),
            "severity",
        ),
        (
            lambda: _quality_state(
                acceptability="ABSTAIN", grade_status="UNRESOLVED", score=None, severity="CRITICAL"
            ),
            "severity",
        ),
        (lambda: _fact_state("PASS", severity="CRITICAL"), "severity"),
        (lambda: _fact_state("ABSTAIN", severity="MAJOR"), "severity"),
        (lambda: _fact_state("FAIL", severity="NONE"), "severity"),
        (lambda: _fact_incomplete_state("ERROR", unresolved=["stale-claim"]), "unresolvedClaimIds"),
        (
            lambda: _fact_incomplete_state("PENDING", unresolved=["stale-claim"]),
            "unresolvedClaimIds",
        ),
    ],
)
def test_result_state_matrix_rejects_forbidden_combinations(build, message: str) -> None:
    item, document = build()

    with pytest.raises(EvaluationContractError, match=message):
        validate_judgment(identify_judgment(document), item)


def _quality_state(
    *,
    status: str = "COMPLETED",
    acceptability: str | None = None,
    grade_status: str | None = None,
    score: int | None = None,
    severity: str = "NONE",
) -> tuple[dict[str, object], dict[str, object]]:
    item = _item(dimension="sequential_fit")
    document = _judgment(item)
    document.update(
        {
            "status": status,
            "acceptability": acceptability,
            "gradeStatus": grade_status,
            "score": score,
            "severity": severity,
        }
    )
    return item, document


def _fact_state(
    verdict: str, *, severity: str
) -> tuple[dict[str, object], dict[str, object]]:
    item = _item()
    document = _fact_judgment(item, verdict)
    document["severity"] = severity
    return item, document


def _fact_incomplete_state(
    status: str, *, unresolved: list[str]
) -> tuple[dict[str, object], dict[str, object]]:
    item = _item()
    document = _fact_judgment(item, "PASS")
    document.update(
        {
            "status": status,
            "verdict": None,
            "severity": "NONE",
            "claimJudgments": [],
            "unresolvedClaimIds": unresolved,
        }
    )
    return item, document


def test_packaged_rubric_is_uncalibrated_and_contains_dimension_specific_criteria() -> None:
    path = files("relationship_quest_eval").joinpath(
        "resources/evaluation/turn-evaluation-rubric-v1.json"
    )
    rubric = json.loads(path.read_text(encoding="utf-8"))

    assert rubric["rubricVersion"] == "rqc-turn-evaluation-rubric-v1"
    assert rubric["productSupport"] == "ENGINEERING_BASELINE"
    assert rubric["calibration"] == "NOT_VALIDATED"
    assert set(rubric["dimensions"]) == {"fact_memory_consistency", "sequential_fit"}
    for dimension in rubric["dimensions"].values():
        assert dimension["applicability"]
        assert dimension["evidenceRequirements"]
        assert dimension["badCriteria"]
        assert dimension["nonBadCounterexamples"]
        assert dimension["goodCriteria"]
        assert dimension["boundaryCases"]["oneToTwo"]
        assert dimension["boundaryCases"]["twoToThree"]
    assert all(anchor["goldScore"] is None for anchor in rubric["reviewAnchors"])


def test_checked_in_offline_example_is_a_valid_synthetic_item() -> None:
    example = json.loads(
        (Path(__file__).parents[1] / "examples" / "turn-evaluation-item-v1.json").read_text(
            encoding="utf-8"
        )
    )

    normalized = validate_evaluation_item(example)

    assert normalized["origin"] == "SYNTHETIC"
    assert normalized["subjectRefs"] is None
    assert normalized["itemId"] == example["itemId"]
    assert normalized["snapshot"]["generationContext"]["status"] == "UNKNOWN"


def test_schema_versions_and_unknown_fields_are_closed() -> None:
    item = _item(dimension="sequential_fit")
    item["schemaVersion"] = "future-version"
    with pytest.raises(EvaluationContractError, match="schemaVersion"):
        validate_evaluation_item(item)

    item = _item(dimension="sequential_fit")
    judgment = _judgment(item)
    judgment["unexpected"] = copy.deepcopy(item)
    judgment = identify_judgment(judgment)
    with pytest.raises(EvaluationContractError, match="unknown fields"):
        validate_judgment(judgment, item)

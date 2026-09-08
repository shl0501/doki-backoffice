from __future__ import annotations

import copy
import json
import math
from importlib.resources import files
from pathlib import Path

import pytest

from relationship_quest_eval.evaluation_contract import (
    EVALUATION_ITEM_SCHEMA_VERSION,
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

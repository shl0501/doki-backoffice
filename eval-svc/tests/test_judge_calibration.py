from __future__ import annotations

import copy
import json
from importlib.resources import files

import pytest
from evaluation_reporting_support import (
    fact_judgment,
    frozen_item,
    judgment,
    qualification_digest,
    trusted_entry,
)

from relationship_quest_eval.evaluation_contract import (
    canonical_sha256,
    identify_evaluation_item,
    identify_judgment,
    sha256_text,
)
from relationship_quest_eval.judge_adapter import (
    JUDGE_INPUT_SERIALIZER_VERSION,
    JUDGE_OUTPUT_SCHEMA_VERSION,
    JudgeSpec,
)
from relationship_quest_eval.judge_calibration import (
    JudgeCalibrationError,
    calibrate,
)


def _policy(
    human_records: list[dict[str, object]],
    *,
    stability: list[dict[str, object]] | None = None,
    qualification: dict[str, object] | None = None,
) -> dict[str, object]:
    policy: dict[str, object] = {
        "schemaVersion": "rqc-judge-calibration-policy-v1",
        "policyId": "calibration-policy-v1",
        "policyVersion": "1",
        "attemptSelection": {"mode": "REQUIRE_SINGLE", "selectedAttemptIds": {}},
        "humanResolution": "UNANIMOUS_OR_ADJUDICATED",
        "trustedHumanRecords": [trusted_entry(record) for record in human_records],
        "judgeSpecs": [],
        "stabilityDiagnostics": stability or [],
        "qualification": qualification,
        "policyApproval": None,
    }
    return policy


def _judge_spec() -> JudgeSpec:
    rubric = json.loads(
        files("relationship_quest_eval")
        .joinpath("resources/evaluation/turn-evaluation-rubric-v1.json")
        .read_text(encoding="utf-8")
    )
    return JudgeSpec.create(
        dimension="sequential_fit",
        model="gpt-test-pinned",
        provider_base_url="https://provider.invalid",
        prompt_version="test-v1",
        instructions="Evaluate only the supplied frozen evidence.",
        rubric=rubric,
        serializer_version=JUDGE_INPUT_SERIALIZER_VERSION,
        output_schema_version=JUDGE_OUTPUT_SCHEMA_VERSION,
        abstention_semantics="Abstain when the frozen evidence is insufficient.",
        max_output_tokens=400,
        timeout_seconds=10.0,
        reasoning_effort=None,
    )


def _family_split_manifest(
    items: list[dict[str, object]], *, development_families: list[str] | None = None
) -> dict[str, object]:
    manifest: dict[str, object] = {
        "manifestId": "split-manifest-v1",
        "manifestVersion": "1",
        "sourceSystem": "dataset-registry",
        "sourceRecordId": "split-record-1",
        "sourceRevision": "1",
        "developmentFamilyIds": development_families or ["development-family"],
        "holdoutFamilyIds": sorted({item["grouping"]["groupId"] for item in items}),
        "holdoutItemIds": sorted(item["itemId"] for item in items),
        "manifestSha256": "TO_BE_BOUND",
    }
    manifest["manifestSha256"] = canonical_sha256(
        {key: value for key, value in manifest.items() if key != "manifestSha256"}
    )
    return manifest


def _complete_qualification_case() -> tuple[
    list[dict[str, object]],
    list[dict[str, object]],
    list[dict[str, object]],
    dict[str, object],
]:
    items = [
        frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        for index in range(4)
    ]
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            acceptability="BAD",
            score=1,
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, item in enumerate(items)
    ]
    spec = _judge_spec()
    judge = []
    for index, item in enumerate(items):
        accepted = index % 2 == 0
        row = judgment(
            item,
            attempt_id=f"judge-{index}",
            origin="LLM",
            acceptability="ACCEPTABLE" if accepted else "BAD",
            score=2 if accepted else 1,
        )
        row["judgeSpecId"] = spec.judge_spec_id
        judge.append(identify_judgment(row))
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "population-1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-record-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256(sorted(item["itemId"] for item in items)),
        },
        "familySplitManifest": _family_split_manifest(items),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 2,
        "metricLimits": {
            "badFalseNegativeRate": {"direction": "MAXIMUM", "value": 1.0},
            "badJudgeCoverage": {"direction": "MINIMUM", "value": 1.0},
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }
    stability = [
        {
            "diagnosticId": "stability-1",
            "kind": "SEMANTIC_STABILITY",
            "status": "CONSISTENT",
            "itemRefs": [item["itemId"] for item in items],
            "judgeSpecId": spec.judge_spec_id,
            "unit": "TURN",
            "dimension": "sequential_fit",
            "rubricVersion": items[0]["rubricVersion"],
            "evidenceView": "PRODUCT_RESPONSE",
        }
    ]
    policy = _policy(human, stability=stability, qualification=qualification)
    policy["judgeSpecs"] = [spec.as_dict()]
    policy["policyApproval"] = {
        "sourceSystem": "governance-store",
        "sourceRecordId": "approval-1",
        "sourceRevision": "1",
        "approvedBy": "quality-owner",
        "approvedAt": "2026-09-08T00:00:00Z",
        "qualificationSha256": qualification_digest(qualification),
    }
    return items, human, judge, policy


def test_calibration_computes_bad_and_ordinal_confusion_with_distinct_denominators() -> None:
    items = [
        frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        for index in range(4)
    ]
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            acceptability=label,
            score=score,
            reviewer=f"reviewer-{index}",
            source_record_id=f"human-source-{index}",
        )
        for index, (item, (label, score)) in enumerate(
            zip(
                items,
                [("BAD", 1), ("BAD", 1), ("ACCEPTABLE", 2), ("ACCEPTABLE", None)],
                strict=True,
            )
        )
    ]
    judge = [
        judgment(
            item,
            attempt_id=f"judge-{index}",
            origin="LLM",
            acceptability=label,
            score=score,
        )
        for index, (item, (label, score)) in enumerate(
            zip(
                items,
                [("ACCEPTABLE", 2), ("BAD", 1), ("BAD", 1), ("ACCEPTABLE", 3)],
                strict=True,
            )
        )
    ]

    result = calibrate(items, human, judge, _policy(human))
    scope = result["scopes"][0]

    assert scope["badDetection"]["confusion"] == {
        "humanBAD_judgeBAD": 1,
        "humanBAD_judgeACCEPTABLE": 1,
        "humanACCEPTABLE_judgeBAD": 1,
        "humanACCEPTABLE_judgeACCEPTABLE": 1,
    }
    assert scope["badDetection"]["humanResolved"] == 4
    assert scope["badDetection"]["comparablePairs"] == 4
    assert scope["badDetection"]["judgeCoverage"] == 1.0
    assert scope["badDetection"]["precision"] == 0.5
    assert scope["badDetection"]["recall"] == 0.5
    assert scope["badDetection"]["falseNegativeItemRefs"] == [items[0]["itemId"]]
    assert scope["badDetection"]["falsePositiveItemRefs"] == [items[2]["itemId"]]
    assert scope["ordinalGrades"]["humanResolved"] == 3
    assert scope["ordinalGrades"]["comparablePairs"] == 3
    assert scope["ordinalGrades"]["confusion"]["1"]["1"] == 1
    assert scope["ordinalGrades"]["confusion"]["1"]["2"] == 1
    assert scope["ordinalGrades"]["confusion"]["2"]["1"] == 1
    assert result["calibrationStatus"] == "NOT_VALIDATED"
    assert result["qualityDecision"] == "HOLD"
    assert "JUDGE_SPEC_NOT_FROZEN" in result["qualificationReasons"]
    reversed_result = calibrate(
        list(reversed(items)),
        list(reversed(human)),
        list(reversed(judge)),
        _policy(list(reversed(human))),
    )
    assert json.dumps(result, sort_keys=True) == json.dumps(reversed_result, sort_keys=True)


def test_human_two_three_disagreement_preserves_acceptability_but_not_grade() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = [
        judgment(
            item,
            attempt_id="human-1",
            origin="HUMAN",
            acceptability="ACCEPTABLE",
            score=2,
            reviewer="reviewer-a",
            source_record_id="source-a",
        ),
        judgment(
            item,
            attempt_id="human-2",
            origin="HUMAN",
            acceptability="ACCEPTABLE",
            score=3,
            reviewer="reviewer-b",
            source_record_id="source-b",
        ),
    ]
    judge = [
        judgment(
            item,
            attempt_id="judge-1",
            origin="LLM",
            acceptability="ACCEPTABLE",
            score=2,
        )
    ]

    result = calibrate([item], human, judge, _policy(human))
    scope = result["scopes"][0]

    assert scope["badDetection"]["humanResolved"] == 1
    assert scope["badDetection"]["comparablePairs"] == 1
    assert scope["ordinalGrades"]["humanResolved"] == 0
    assert scope["humanResolution"]["acceptabilityResolvedGradeUnresolved"] == 1
    assert scope["humanResolution"]["rawTrustedLabelCount"] == 2
    assert [record["judgmentId"] for record in result["trustedHumanRecords"]] == sorted(
        record["judgmentId"] for record in human
    )
    assert all(record["recordRole"] == "INDEPENDENT" for record in result["trustedHumanRecords"])


def test_same_reviewer_revisions_do_not_become_independent_votes() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    first = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        acceptability="ACCEPTABLE",
        score=2,
        reviewer="reviewer-a",
        source_record_id="source-a",
        source_revision="1",
    )
    second = judgment(
        item,
        attempt_id="human-2",
        origin="HUMAN",
        acceptability="ACCEPTABLE",
        score=3,
        reviewer="reviewer-a",
        source_record_id="source-a",
        source_revision="2",
    )
    judge = [judgment(item, attempt_id="judge-1", origin="LLM", score=3)]

    scope = calibrate([item], [first, second], judge, _policy([first, second]))["scopes"][0]

    assert scope["humanResolution"]["uniqueReviewerCount"] == 1
    assert scope["humanResolution"]["duplicateReviewerRevisionCount"] == 1
    assert scope["badDetection"]["humanResolved"] == 0
    assert scope["ordinalGrades"]["humanResolved"] == 0


def test_conflicting_reviewer_revisions_prevent_unanimity_with_other_reviewers() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    conflicting = [
        judgment(
            item,
            attempt_id="human-1",
            origin="HUMAN",
            acceptability="ACCEPTABLE",
            score=2,
            reviewer="reviewer-a",
            source_record_id="source-a",
            source_revision="1",
        ),
        judgment(
            item,
            attempt_id="human-2",
            origin="HUMAN",
            acceptability="BAD",
            score=1,
            reviewer="reviewer-a",
            source_record_id="source-a",
            source_revision="2",
        ),
        judgment(
            item,
            attempt_id="human-3",
            origin="HUMAN",
            acceptability="ACCEPTABLE",
            score=2,
            reviewer="reviewer-b",
            source_record_id="source-b",
        ),
    ]
    judge = [judgment(item, attempt_id="judge-1", origin="LLM", score=2)]

    scope = calibrate([item], conflicting, judge, _policy(conflicting))["scopes"][0]

    assert scope["badDetection"]["humanResolved"] == 0
    assert scope["ordinalGrades"]["humanResolved"] == 0
    assert scope["humanResolution"]["conflictingReviewerHistoryItems"] == 1


def test_self_claimed_human_verification_is_not_trusted_without_inventory() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")

    result = calibrate([item], [human], [judge], _policy([]))

    assert result["scopes"][0]["badDetection"]["humanResolved"] == 0
    assert result["evidenceExclusions"] == [
        {
            "judgmentId": human["judgmentId"],
            "itemId": item["itemId"],
            "reason": "HUMAN_RECORD_NOT_IN_TRUSTED_INVENTORY",
        }
    ]
    assert "NO_TRUSTED_HUMAN_RECORDS" in result["qualificationReasons"]


def test_synthetic_records_are_calculation_data_not_empirical_calibration_labels() -> None:
    item = frozen_item(0)
    synthetic_human_slot = judgment(item, attempt_id="human-1", origin="SYNTHETIC")
    synthetic_judge_slot = judgment(item, attempt_id="judge-1", origin="SYNTHETIC")

    result = calibrate(
        [item], [synthetic_human_slot], [synthetic_judge_slot], _policy([])
    )

    assert result["trustedHumanRecordCount"] == 0
    assert len(result["scopes"]) == 1
    assert result["scopes"][0]["scope"]["judgeSpecId"] is None
    assert "JUDGE_INSTRUMENT_NOT_PROVIDED" in result["scopes"][0][
        "qualificationReasons"
    ]
    assert {row["reason"] for row in result["evidenceExclusions"]} == {
        "HUMAN_ORIGIN_NOT_HUMAN",
        "JUDGE_ORIGIN_NOT_LLM",
    }
    assert result["calibrationStatus"] == "NOT_VALIDATED"
    assert result["qualityDecision"] == "HOLD"


def test_calibration_requires_predeclared_selection_for_judge_retries() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    first = judgment(item, attempt_id="judge-1", origin="LLM", acceptability="BAD", score=1)
    second = judgment(item, attempt_id="judge-2", origin="LLM", score=3)

    with pytest.raises(JudgeCalibrationError, match="predeclared attempt selection"):
        calibrate([item], [human], [first, second], _policy([human]))

    policy = _policy([human])
    policy["attemptSelection"] = {
        "mode": "EXPLICIT",
        "selectedAttemptIds": {item["itemId"]: "judge-1"},
    }
    scope = calibrate([item], [human], [second, first], policy)["scopes"][0]
    assert scope["badDetection"]["falsePositiveItemRefs"] == [item["itemId"]]


def test_stability_disagreement_is_reported_and_cannot_be_majority_smoothed() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")
    diagnostic = {
        "diagnosticId": "order-check-1",
        "kind": "AB_ORDER_REVERSAL",
        "status": "DISAGREEMENT",
        "itemRefs": [item["itemId"]],
        "judgeSpecId": "synthetic-judge-spec-v1",
        "unit": "TURN",
        "dimension": "sequential_fit",
        "rubricVersion": item["rubricVersion"],
        "evidenceView": "PRODUCT_RESPONSE",
    }

    result = calibrate([item], [human], [judge], _policy([human], stability=[diagnostic]))

    assert result["stability"] == {
        "diagnosticCount": 1,
        "disagreementCount": 1,
        "notRunCount": 0,
        "disagreementDiagnosticRefs": ["order-check-1"],
    }
    assert "STABILITY_DISAGREEMENT" in result["qualificationReasons"]


def test_stability_diagnostic_must_bind_the_calibrated_judge_spec() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")
    diagnostic = {
        "diagnosticId": "order-check-1",
        "kind": "AB_ORDER_REVERSAL",
        "status": "CONSISTENT",
        "itemRefs": [item["itemId"]],
        "judgeSpecId": "different-judge-spec",
        "unit": "TURN",
        "dimension": "sequential_fit",
        "rubricVersion": item["rubricVersion"],
        "evidenceView": "PRODUCT_RESPONSE",
    }

    with pytest.raises(JudgeCalibrationError, match="calibrated Judge spec"):
        calibrate([item], [human], [judge], _policy([human], stability=[diagnostic]))


def test_fact_calibration_uses_a_separate_fail_pass_confusion_matrix() -> None:
    items = [
        frozen_item(
            index,
            dimension="fact_memory_consistency",
            origin="RUNTIME_CAPTURE",
            group_id=f"family-{index}",
        )
        for index in range(4)
    ]
    human = [
        fact_judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            verdict=verdict,
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, (item, verdict) in enumerate(
            zip(items, ["FAIL", "FAIL", "PASS", "PASS"], strict=True)
        )
    ]
    judge = [
        fact_judgment(
            item,
            attempt_id=f"judge-{index}",
            origin="LLM",
            verdict=verdict,
        )
        for index, (item, verdict) in enumerate(
            zip(items, ["PASS", "FAIL", "FAIL", "PASS"], strict=True)
        )
    ]

    scope = calibrate(items, human, judge, _policy(human))["scopes"][0]

    assert scope["factDecisions"]["confusion"] == {
        "humanFAIL_judgeFAIL": 1,
        "humanFAIL_judgePASS": 1,
        "humanPASS_judgeFAIL": 1,
        "humanPASS_judgePASS": 1,
    }
    assert scope["factDecisions"]["precision"] == 0.5
    assert scope["factDecisions"]["recall"] == 0.5
    assert scope["factDecisions"]["falseNegativeItemRefs"] == [items[0]["itemId"]]
    assert scope["factDecisions"]["falsePositiveItemRefs"] == [items[2]["itemId"]]
    assert scope["factualResponseOpportunity"] == {
        "factualResponseRequired": 0,
        "factualResponseNotRequired": 0,
        "factualResponseRequirementUnknown": 4,
        "judgeNotApplicable": 0,
        "observedNotApplicableRate": 0.0,
    }
    assert all(
        row["factualResponseRequirementUnknown"] == 1
        for row in scope["denominatorsByConversationLength"]
    )
    assert "badDetection" not in scope


def test_calibration_does_not_pool_distinct_product_scopes() -> None:
    items = []
    for index, character in enumerate(("character:a", "character:b")):
        item = frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        item["productScope"]["targetCharacterRef"] = character
        item["productScope"]["characterContractVersion"] = "character-contract-v1"
        items.append(identify_evaluation_item(item))
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, item in enumerate(items)
    ]
    judge = [
        judgment(item, attempt_id=f"judge-{index}", origin="LLM")
        for index, item in enumerate(items)
    ]

    scopes = calibrate(items, human, judge, _policy(human))["scopes"]

    assert len(scopes) == 2
    assert [scope["scope"]["productScope"]["targetCharacterRef"] for scope in scopes] == [
        "character:a",
        "character:b",
    ]
    assert all(scope["badDetection"]["humanResolved"] == 1 for scope in scopes)


def test_human_provenance_counts_stay_with_their_dimension_scope() -> None:
    quality_item = frozen_item(0, origin="RUNTIME_CAPTURE", group_id="quality-family")
    fact_item = frozen_item(
        1,
        dimension="fact_memory_consistency",
        origin="RUNTIME_CAPTURE",
        group_id="fact-family",
    )
    quality_human = judgment(
        quality_item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="quality-reviewer",
        source_record_id="quality-source",
    )
    fact_human = fact_judgment(
        fact_item,
        attempt_id="human-2",
        origin="HUMAN",
        reviewer="fact-reviewer",
        source_record_id="fact-source",
    )
    quality_judge = judgment(quality_item, attempt_id="judge-1", origin="LLM")
    fact_judge = fact_judgment(fact_item, attempt_id="judge-2", origin="LLM")

    scopes = calibrate(
        [quality_item, fact_item],
        [quality_human, fact_human],
        [quality_judge, fact_judge],
        _policy([quality_human, fact_human]),
    )["scopes"]
    by_dimension = {scope["scope"]["dimension"]: scope for scope in scopes}

    assert by_dimension["sequential_fit"]["humanResolution"]["rawTrustedLabelCount"] == 1
    assert (
        by_dimension["fact_memory_consistency"]["humanResolution"]["rawTrustedLabelCount"]
        == 1
    )


def test_qualification_limits_require_separately_bound_policy_approval() -> None:
    item = frozen_item(0, origin="ASSISTANT_PROPOSED")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "held-out-human-review-v1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256([item["itemId"]]),
        },
        "familySplitManifest": _family_split_manifest([item]),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 2,
        "metricLimits": {
            "badFalseNegativeRate": {"direction": "MAXIMUM", "value": 0.2}
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }
    policy = _policy([human], qualification=qualification)
    spec = _judge_spec()
    judge["judgeSpecId"] = spec.judge_spec_id
    judge = identify_judgment(judge)
    policy["judgeSpecs"] = [spec.as_dict()]
    policy["policyApproval"] = {
        "sourceSystem": "governance-store",
        "sourceRecordId": "approval-1",
        "sourceRevision": "1",
        "approvedBy": "quality-owner",
        "approvedAt": "2026-09-08T00:00:00Z",
        "qualificationSha256": qualification_digest(qualification),
    }

    result = calibrate([item], [human], [judge], policy)
    assert "INSUFFICIENT_INDEPENDENT_FAMILIES" in result["qualificationReasons"]
    assert "STABILITY_NOT_PROVIDED" in result["qualificationReasons"]
    assert "JUDGE_SPEC_NOT_FROZEN" not in result["qualificationReasons"]
    assert "NON_EMPIRICAL_ITEM_ORIGIN" not in result["qualificationReasons"]
    assert result["dataOrigins"]["items"] == ["ASSISTANT_PROPOSED"]
    assert result["qualification"]["metricLimits"] == qualification["metricLimits"]
    assert result["qualityDecision"] == "HOLD"
    assert result["scopes"][0]["calibrationStatus"] == "INSUFFICIENT"

    bad_policy = copy.deepcopy(policy)
    bad_policy["policyApproval"]["qualificationSha256"] = "0" * 64
    with pytest.raises(JudgeCalibrationError, match="qualification content"):
        calibrate([item], [human], [judge], bad_policy)


def test_missing_approval_and_held_out_mismatch_remain_insufficient() -> None:
    item = frozen_item(0, origin="ASSISTANT_PROPOSED")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "held-out-human-review-v1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256([item["itemId"]]),
        },
        "familySplitManifest": _family_split_manifest([item]),
        "heldOutSplit": {
            "name": "WRONG_SPLIT",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 1,
        "metricLimits": {
            "badJudgeCoverage": {"direction": "MINIMUM", "value": 1.0}
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }

    result = calibrate([item], [human], [judge], _policy([human], qualification=qualification))

    assert result["calibrationStatus"] == "INSUFFICIENT"
    assert "POLICY_APPROVAL_NOT_PROVIDED" in result["qualificationReasons"]
    assert "HELD_OUT_SPLIT_MISMATCH" in result["qualificationReasons"]
    assert result["qualityDecision"] == "HOLD"


def test_split_manifest_rejects_development_holdout_family_overlap() -> None:
    item = frozen_item(0, origin="RUNTIME_CAPTURE")
    human = judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    judge = judgment(item, attempt_id="judge-1", origin="LLM")
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "population-1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-record-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256([item["itemId"]]),
        },
        "familySplitManifest": _family_split_manifest(
            [item], development_families=["family-1"]
        ),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 1,
        "metricLimits": {
            "badJudgeCoverage": {"direction": "MINIMUM", "value": 1.0}
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }

    with pytest.raises(JudgeCalibrationError, match="development and holdout families"):
        calibrate([item], [human], [judge], _policy([human], qualification=qualification))


def test_post_result_approval_checks_every_supplied_judge_retry() -> None:
    items = [
        frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        for index in range(2)
    ]
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            acceptability="BAD",
            score=1,
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, item in enumerate(items)
    ]
    spec = _judge_spec()
    judge = []
    for index, item in enumerate(items):
        row = judgment(
            item,
            attempt_id=f"judge-{index}",
            origin="LLM",
            acceptability="BAD",
            score=1,
        )
        row["recordedAt"] = f"2026-09-09T00:{40 + index}:00Z"
        row["judgeSpecId"] = spec.judge_spec_id
        judge.append(identify_judgment(row))
    preapproval_retry = copy.deepcopy(judge[0])
    preapproval_retry["attemptId"] = "judge-preapproval-retry"
    preapproval_retry["recordedAt"] = "2026-09-09T00:20:00Z"
    preapproval_retry = identify_judgment(preapproval_retry)
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "population-1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-record-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256(sorted(item["itemId"] for item in items)),
        },
        "familySplitManifest": _family_split_manifest(items),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 2,
        "metricLimits": {
            "badFalseNegativeRate": {"direction": "MAXIMUM", "value": 0.2}
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }
    policy = _policy(human, qualification=qualification)
    policy["judgeSpecs"] = [spec.as_dict()]
    policy["attemptSelection"] = {
        "mode": "EXPLICIT",
        "selectedAttemptIds": {
            items[0]["itemId"]: "judge-0",
            items[1]["itemId"]: "judge-1",
        },
    }
    policy["policyApproval"] = {
        "sourceSystem": "governance-store",
        "sourceRecordId": "approval-1",
        "sourceRevision": "1",
        "approvedBy": "quality-owner",
        "approvedAt": "2026-09-09T00:30:00Z",
        "qualificationSha256": qualification_digest(qualification),
    }
    diagnostic = {
        "diagnosticId": "stability-1",
        "kind": "SEMANTIC_STABILITY",
        "status": "CONSISTENT",
        "itemRefs": [item["itemId"] for item in items],
        "judgeSpecId": spec.judge_spec_id,
        "unit": "TURN",
        "dimension": "sequential_fit",
        "rubricVersion": items[0]["rubricVersion"],
        "evidenceView": "PRODUCT_RESPONSE",
    }
    policy["stabilityDiagnostics"] = [diagnostic]

    result = calibrate(items, human, [*judge, preapproval_retry], policy)

    assert "POLICY_NOT_APPROVED_BEFORE_JUDGE_ATTEMPTS" in result["qualificationReasons"]
    assert "POLICY_NOT_APPROVED_BEFORE_JUDGE_ATTEMPTS" in result["scopes"][0][
        "qualificationReasons"
    ]
    assert result["calibrationStatus"] == "INSUFFICIENT"


def test_coverage_only_policy_cannot_qualify_and_missing_metric_is_per_scope() -> None:
    items = []
    for index, character in enumerate(("character:a", "character:b")):
        item = frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        item["productScope"]["targetCharacterRef"] = character
        item["productScope"]["characterContractVersion"] = "character-contract-v1"
        items.append(identify_evaluation_item(item))
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, item in enumerate(items)
    ]
    judge = [judgment(items[0], attempt_id="judge-0", origin="LLM")]
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "population-1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-record-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256(sorted(item["itemId"] for item in items)),
        },
        "familySplitManifest": _family_split_manifest(items),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 1,
        "metricLimits": {
            "badJudgeCoverage": {"direction": "MINIMUM", "value": 1.0},
            "badFalseNegativeRate": {"direction": "MAXIMUM", "value": 0.2},
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }
    policy = _policy(human, qualification=qualification)

    result = calibrate(items, human, judge, policy)
    scopes = {
        scope["scope"]["productScope"]["targetCharacterRef"]: scope
        for scope in result["scopes"]
    }

    assert scopes["character:a"]["calibrationStatus"] == "INSUFFICIENT"
    assert "UNCERTAINTY_BACKED_METRIC_NOT_ESTIMATED:badFalseNegativeRate" in scopes[
        "character:a"
    ]["qualificationReasons"]
    assert scopes["character:b"]["calibrationStatus"] == "INSUFFICIENT"
    assert "METRIC_LIMIT_NOT_MET:badJudgeCoverage" in scopes["character:b"][
        "qualificationReasons"
    ]
    assert "METRIC_NOT_ESTIMATED:badFalseNegativeRate" in scopes["character:b"][
        "qualificationReasons"
    ]
    assert result["calibrationStatus"] == "INSUFFICIENT"
    rows = scopes["character:a"]["qualification"]["metricEvaluations"]
    fn_row = next(row for row in rows if row["metric"] == "badFalseNegativeRate")
    assert fn_row["passed"] is None
    assert fn_row["uncertaintyStatus"] == "NOT_ESTIMATED"


def test_stability_failures_remain_local_to_the_matching_product_scope() -> None:
    items = []
    for index, character in enumerate(("character:a", "character:b")):
        item = frozen_item(index, origin="RUNTIME_CAPTURE", group_id=f"family-{index}")
        item["productScope"]["targetCharacterRef"] = character
        item["productScope"]["characterContractVersion"] = "character-contract-v1"
        items.append(identify_evaluation_item(item))
    human = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            reviewer=f"reviewer-{index}",
            source_record_id=f"source-{index}",
        )
        for index, item in enumerate(items)
    ]
    judge = [
        judgment(item, attempt_id=f"judge-{index}", origin="LLM")
        for index, item in enumerate(items)
    ]
    qualification = {
        "useCase": "REVIEW_TRIAGE",
        "evaluationPopulation": {
            "populationId": "population-1",
            "populationVersion": "1",
            "purpose": "EMPIRICAL_CALIBRATION",
            "sourceSystem": "dataset-registry",
            "sourceRecordId": "population-record-1",
            "sourceRevision": "1",
            "itemIdsSha256": canonical_sha256(sorted(item["itemId"] for item in items)),
        },
        "familySplitManifest": _family_split_manifest(items),
        "heldOutSplit": {
            "name": "TEST",
            "assignmentVersion": "synthetic-v1",
            "samplingPolicyId": "sampling-v1",
            "samplingPolicyVersion": "1",
        },
        "minimumIndependentFamilies": 1,
        "metricLimits": {
            "badFalseNegativeRate": {"direction": "MAXIMUM", "value": 1.0}
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 3,
        },
    }
    stability = [
        {
            "diagnosticId": f"stability-{index}",
            "kind": "SEMANTIC_STABILITY",
            "status": status,
            "itemRefs": [item["itemId"]],
            "judgeSpecId": "synthetic-judge-spec-v1",
            "unit": "TURN",
            "dimension": "sequential_fit",
            "rubricVersion": item["rubricVersion"],
            "evidenceView": "PRODUCT_RESPONSE",
        }
        for index, (item, status) in enumerate(
            zip(items, ("DISAGREEMENT", "CONSISTENT"), strict=True)
        )
    ]
    result = calibrate(
        items,
        human,
        judge,
        _policy(human, stability=stability, qualification=qualification),
    )
    scopes = {
        scope["scope"]["productScope"]["targetCharacterRef"]: scope
        for scope in result["scopes"]
    }

    assert "STABILITY_DISAGREEMENT" in scopes["character:a"]["qualificationReasons"]
    assert "STABILITY_DISAGREEMENT" not in scopes["character:b"][
        "qualificationReasons"
    ]


def test_complete_scope_can_validate_without_granting_product_approval() -> None:
    items, human, judge, policy = _complete_qualification_case()

    result = calibrate(items, human, judge, policy)

    assert result["calibrationStatus"] == "VALIDATED"
    assert result["qualificationReasons"] == []
    assert result["scopes"][0]["calibrationStatus"] == "VALIDATED"
    assert result["scopes"][0]["qualificationReasons"] == []
    assert result["qualityDecision"] == "HOLD"
    metric_rows = {
        row["metric"]: row
        for row in result["scopes"][0]["qualification"]["metricEvaluations"]
    }
    assert metric_rows["badFalseNegativeRate"]["uncertaintyStatus"] == "DESCRIPTIVE"
    assert metric_rows["badFalseNegativeRate"]["passed"] is True
    assert metric_rows["badJudgeCoverage"]["passed"] is True


@pytest.mark.parametrize("verification_status", ["UNVERIFIED", "REJECTED"])
def test_nonverified_human_rows_cannot_qualify_even_when_in_trusted_inventory(
    verification_status: str,
) -> None:
    items, human, judge, policy = _complete_qualification_case()
    changed_human = []
    for row in human:
        row = copy.deepcopy(row)
        row["humanProvenance"]["verificationStatus"] = verification_status
        changed_human.append(identify_judgment(row))
    policy["trustedHumanRecords"] = [trusted_entry(row) for row in changed_human]

    result = calibrate(items, changed_human, judge, policy)

    assert result["calibrationStatus"] == "INSUFFICIENT"
    assert result["trustedHumanRecordCount"] == 0
    assert "NO_TRUSTED_HUMAN_RECORDS" in result["qualificationReasons"]
    assert {row["reason"] for row in result["evidenceExclusions"]} == {
        "HUMAN_PROVENANCE_NOT_VERIFIED"
    }
    assert {
        row["verificationStatus"] for row in result["humanRecordDiagnostics"]
    } == {verification_status}


def test_absent_population_dimension_gets_a_missing_instrument_scope() -> None:
    items, human, judge, policy = _complete_qualification_case()
    fact_item = frozen_item(
        4,
        dimension="fact_memory_consistency",
        origin="RUNTIME_CAPTURE",
        group_id="fact-family",
    )
    items.append(fact_item)
    qualification = policy["qualification"]
    qualification["evaluationPopulation"]["itemIdsSha256"] = canonical_sha256(
        sorted(item["itemId"] for item in items)
    )
    qualification["familySplitManifest"] = _family_split_manifest(items)
    policy["policyApproval"]["qualificationSha256"] = qualification_digest(qualification)

    result = calibrate(items, human, judge, policy)
    fact_scope = next(
        scope
        for scope in result["scopes"]
        if scope["scope"]["dimension"] == "fact_memory_consistency"
    )

    assert result["calibrationStatus"] == "INSUFFICIENT"
    assert result["evaluatedDimensions"] == [
        "fact_memory_consistency",
        "sequential_fit",
    ]
    assert fact_scope["scope"]["judgeSpecId"] is None
    assert fact_scope["calibrationStatus"] == "INSUFFICIENT"
    assert "JUDGE_INSTRUMENT_NOT_PROVIDED" in fact_scope["qualificationReasons"]
    assert "JUDGE_INSTRUMENT_NOT_PROVIDED" in result["qualificationReasons"]


@pytest.mark.parametrize(
    "hidden_reference",
    ["source", "structured_record", "correction_reference"],
)
def test_human_evidence_must_match_the_product_response_view(
    hidden_reference: str,
) -> None:
    item = frozen_item(
        0,
        dimension="fact_memory_consistency",
        origin="RUNTIME_CAPTURE",
    )
    hidden_text = "미래에 추가된 캐릭터 발화"
    item["snapshot"]["sourceRecords"].append(
        {
            "sourceId": "future-character",
            "sourceType": "TRANSCRIPT_TURN",
            "speaker": "CHARACTER",
            "occurredAt": "2026-09-09T00:00:04Z",
            "sequence": 4,
            "text": hidden_text,
            "contentSha256": sha256_text(hidden_text),
        }
    )
    item["snapshot"]["corrections"].append(
        {
            "correctionId": "future-correction",
            "targetRefs": ["detail-1"],
            "authority": "USER_SELF_REPORT",
            "occurredAt": "2026-09-09T00:00:04Z",
            "text": "A correction recorded after the committed output.",
            "evidenceSourceRefs": ["user-1"],
        }
    )
    item["snapshot"]["asOfTime"] = "2026-09-09T00:00:04Z"
    item["snapshot"]["contextCoverage"]["endTime"] = "2026-09-09T00:00:04Z"
    item["snapshot"]["contextCoverage"]["asOfTime"] = "2026-09-09T00:00:04Z"
    item = identify_evaluation_item(item)
    human = fact_judgment(
        item,
        attempt_id="human-1",
        origin="HUMAN",
        verdict="FAIL",
        reviewer="reviewer-a",
        source_record_id="source-a",
    )
    source_by_id = {
        source["sourceId"]: source for source in item["snapshot"]["sourceRecords"]
    }
    if hidden_reference == "source":
        human["contextEvidenceRefs"].append(
            {
                "kind": "CONTEXT_QUOTE",
                "snapshotId": item["snapshot"]["snapshotId"],
                "sourceId": "future-character",
                "recordId": None,
                "quote": hidden_text,
                "start": 0,
                "end": len(hidden_text),
            }
        )
    elif hidden_reference == "structured_record":
        user_text = source_by_id["user-1"]["text"]
        human["contextEvidenceRefs"].append(
            {
                "kind": "CORRECTION_RECORD",
                "snapshotId": item["snapshot"]["snapshotId"],
                "sourceId": "user-1",
                "recordId": "future-correction",
                "quote": user_text,
                "start": 0,
                "end": len(user_text),
            }
        )
    else:
        human["claimJudgments"][0]["correctionRefs"].append("future-correction")
    human = identify_judgment(human)

    result = calibrate([item], [human], [], _policy([human]))

    assert result["trustedHumanRecordCount"] == 0
    assert result["evidenceExclusions"] == [
        {
            "judgmentId": human["judgmentId"],
            "itemId": item["itemId"],
            "reason": "HUMAN_EVIDENCE_OUTSIDE_PRODUCT_RESPONSE_VIEW",
        }
    ]
    diagnostic = result["humanRecordDiagnostics"][0]
    assert diagnostic["sourceRecordId"] == "source-a"
    assert diagnostic["eligibility"] == "EXCLUDED"


def test_calibration_retains_conversation_length_denominators_and_exact_raw_rows() -> None:
    item = frozen_item(2, origin="RUNTIME_CAPTURE", group_id="family-a")
    adjudications = [
        judgment(
            item,
            attempt_id=f"human-{index}",
            origin="HUMAN",
            reviewer="adjudicator",
            source_record_id=f"adjudication-source-{index}",
            adjudication_record_id="adjudication-1",
        )
        for index in range(2)
    ]
    policy = _policy(adjudications)
    policy["trustedHumanRecords"] = [
        trusted_entry(record, role="ADJUDICATION") for record in adjudications
    ]
    judge = [judgment(item, attempt_id="judge-1", origin="LLM")]

    scope = calibrate([item], adjudications, judge, policy)["scopes"][0]

    assert scope["humanResolution"]["rawTrustedLabelCount"] == 2
    assert scope["denominatorsByConversationLength"] == [
        {
            "conversationLengthTurns": 3,
            "frozenItems": 1,
            "humanAcceptabilityResolved": 1,
            "badComparablePairs": 1,
            "humanGradeResolved": 1,
            "ordinalComparablePairs": 1,
        }
    ]

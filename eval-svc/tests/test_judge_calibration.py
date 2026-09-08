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
    assert result["scopes"] == []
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

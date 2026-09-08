from __future__ import annotations

import copy
import json

import pytest
from evaluation_reporting_support import (
    fact_judgment,
    frozen_item,
    judgment,
    not_applicable_fact_judgment,
)

from relationship_quest_eval.evaluation_contract import (
    identify_evaluation_item,
    identify_judgment,
)
from relationship_quest_eval.evaluation_report import (
    EvaluationReportError,
    build_evaluation_report,
)


def _policy(*, selected: dict[str, str] | None = None) -> dict[str, object]:
    return {
        "schemaVersion": "rqc-evaluation-report-policy-v1",
        "policyId": "synthetic-calculation-policy",
        "policyVersion": "1",
        "attemptSelection": {
            "mode": "EXPLICIT" if selected is not None else "REQUIRE_SINGLE",
            "selectedAttemptIds": selected or {},
        },
        "expectedJudgeSpecIds": {
            "sequential_fit": "synthetic-judge-spec-v1",
            "fact_memory_consistency": "synthetic-judge-spec-v1",
        },
        "uncertainty": {
            "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
            "samples": 1000,
            "confidence": 0.95,
            "seed": 7,
        },
    }


def test_synthetic_report_keeps_acceptability_and_grade_denominators_separate() -> None:
    items = [frozen_item(index) for index in range(10)]
    outcomes = [
        ("BAD", 1),
        ("BAD", 1),
        ("ACCEPTABLE", 2),
        ("ACCEPTABLE", 2),
        ("ACCEPTABLE", 3),
        ("ACCEPTABLE", 3),
        ("ACCEPTABLE", None),
        ("ACCEPTABLE", None),
    ]
    judgments = [
        judgment(item, attempt_id=f"attempt-{index}", acceptability=label, score=score)
        for index, (item, (label, score)) in enumerate(
            zip(items[:8], outcomes, strict=True)
        )
    ]

    report = build_evaluation_report(
        {"frozenItems": items, "judgments": judgments}, _policy()
    )
    scope = report["scopes"][0]

    assert scope["counts"] == {
        "frozenItems": 10,
        "eligible": 10,
        "acceptabilityResolved": 8,
        "bad": 2,
        "acceptable": 6,
        "acceptabilityUnresolved": 2,
        "gradeResolved": 6,
        "gradeUnresolvedAcceptable": 2,
        "pending": 2,
        "error": 0,
        "abstain": 0,
        "notApplicable": 0,
    }
    assert scope["metrics"] == {
        "observedBadRate": 0.25,
        "missingLabelSensitivity": [0.2, 0.4],
        "meanGrade": 2.0,
        "goodRate": 1 / 3,
        "gradeCoverage": 0.75,
    }
    assert scope["lineage"] == {
        "knownIndependentFamilies": 1,
        "unknownLineageItems": 0,
        "knownSamplingStrata": ["BOUNDARY"],
        "unknownSplitItems": 0,
    }
    assert scope["uncertainty"]["status"] == "INSUFFICIENT"
    assert "FEWER_THAN_TWO_INDEPENDENT_FAMILIES" in scope["uncertainty"]["reasons"]
    assert report["executionStatus"] == "COMPLETED"
    assert report["calibrationStatus"] == "NOT_VALIDATED"
    assert report["qualityDecision"] == "HOLD"
    assert report["productApproval"] == "NOT_EVALUATED"
    assert report["dataOrigins"] == {
        "items": ["SYNTHETIC"],
        "judgments": ["SYNTHETIC"],
    }

    reversed_report = build_evaluation_report(
        {"frozenItems": list(reversed(items)), "judgments": list(reversed(judgments))},
        _policy(),
    )
    assert json.dumps(report, sort_keys=True) == json.dumps(reversed_report, sort_keys=True)


def test_report_requires_predeclared_duplicate_attempt_selection() -> None:
    item = frozen_item(0)
    first = judgment(item, attempt_id="attempt-1", acceptability="BAD", score=1)
    second = judgment(item, attempt_id="attempt-2", acceptability="ACCEPTABLE", score=3)

    with pytest.raises(EvaluationReportError, match="predeclared attempt selection"):
        build_evaluation_report(
            {"frozenItems": [item], "judgments": [first, second]}, _policy()
        )

    report = build_evaluation_report(
        {"frozenItems": [item], "judgments": [second, first]},
        _policy(selected={item["itemId"]: "attempt-1"}),
    )
    assert report["scopes"][0]["counts"]["bad"] == 1
    assert report["selectedAttempts"] == [
        {
            "itemId": item["itemId"],
            "judgeSpecId": "synthetic-judge-spec-v1",
            "attemptId": "attempt-1",
            "judgmentId": first["judgmentId"],
        }
    ]


def test_report_rejects_out_of_universe_and_conflicting_attempt_identity() -> None:
    item = frozen_item(0)
    other = frozen_item(1)
    out_of_universe = judgment(other, attempt_id="attempt-1")

    with pytest.raises(EvaluationReportError, match="outside the frozen item universe"):
        build_evaluation_report(
            {"frozenItems": [item], "judgments": [out_of_universe]}, _policy()
        )

    original = judgment(item, attempt_id="attempt-1")
    conflict = copy.deepcopy(original)
    conflict["reasonCode"] = "CONFLICT"
    conflict = identify_judgment(conflict)
    with pytest.raises(EvaluationReportError, match="conflicting duplicate attempt identity"):
        build_evaluation_report(
            {"frozenItems": [item], "judgments": [original, conflict]}, _policy()
        )


def test_fact_report_keeps_not_applicable_and_zero_denominators_explicit() -> None:
    items = [frozen_item(index, dimension="fact_memory_consistency") for index in range(3)]
    judgments = [
        not_applicable_fact_judgment(items[0], attempt_id="attempt-0"),
        fact_judgment(items[1], attempt_id="attempt-1", verdict="ABSTAIN"),
    ]

    scope = build_evaluation_report(
        {"frozenItems": items, "judgments": judgments}, _policy()
    )["scopes"][0]

    assert scope["counts"] == {
        "frozenItems": 3,
        "eligible": 2,
        "decisionResolved": 0,
        "pass": 0,
        "fail": 0,
        "decisionUnresolved": 2,
        "pending": 1,
        "error": 0,
        "abstain": 1,
        "notApplicable": 1,
        "factualResponseRequired": 0,
        "factualResponseNotRequired": 0,
        "factualResponseRequirementUnknown": 3,
    }
    assert scope["metrics"] == {
        "observedFailureRate": None,
        "observedNotApplicableRate": pytest.approx(1 / 3),
        "missingLabelSensitivity": [0.0, 1.0],
    }


def test_fact_report_separates_declared_opportunities_from_observed_na() -> None:
    legacy = frozen_item(0, dimension="fact_memory_consistency")
    required = frozen_item(1, dimension="fact_memory_consistency")
    required["schemaVersion"] = "rqc-turn-evaluation-item-v2"
    required["factualResponseRequired"] = True
    required = identify_evaluation_item(required)
    not_required = frozen_item(2, dimension="fact_memory_consistency")
    not_required["schemaVersion"] = "rqc-turn-evaluation-item-v2"
    not_required["factualResponseRequired"] = False
    not_required = identify_evaluation_item(not_required)

    scope = build_evaluation_report(
        {
            "frozenItems": [legacy, required, not_required],
            "judgments": [
                not_applicable_fact_judgment(required, attempt_id="attempt-1")
            ],
        },
        _policy(),
    )["scopes"][0]

    assert scope["counts"]["factualResponseRequired"] == 1
    assert scope["counts"]["factualResponseNotRequired"] == 1
    assert scope["counts"]["factualResponseRequirementUnknown"] == 1
    assert scope["metrics"]["observedNotApplicableRate"] == pytest.approx(1 / 3)
    by_length = {
        row["conversationLengthTurns"]: row
        for row in scope["denominatorsByConversationLength"]
    }
    assert by_length[2]["factualResponseRequired"] == 1
    assert by_length[1]["factualResponseRequirementUnknown"] == 1


def test_error_outcome_remains_in_eligible_unresolved_denominator() -> None:
    item = frozen_item(0)
    error = judgment(item, attempt_id="attempt-1")
    error.update(
        {
            "status": "ERROR",
            "acceptability": None,
            "gradeStatus": None,
            "score": None,
            "reasonCode": "PROVIDER_ERROR",
            "severity": "NONE",
        }
    )
    error = identify_judgment(error)

    scope = build_evaluation_report(
        {"frozenItems": [item], "judgments": [{"judgment": error}]}, _policy()
    )["scopes"][0]

    assert scope["counts"]["eligible"] == 1
    assert scope["counts"]["acceptabilityUnresolved"] == 1
    assert scope["counts"]["error"] == 1
    assert scope["metrics"]["observedBadRate"] is None
    assert scope["metrics"]["missingLabelSensitivity"] == [0.0, 1.0]


def test_two_evaluated_dimensions_do_not_imply_product_approval() -> None:
    quality_item = frozen_item(0)
    fact_item = frozen_item(1, dimension="fact_memory_consistency")
    records = {
        "frozenItems": [quality_item, fact_item],
        "judgments": [
            judgment(quality_item, attempt_id="attempt-1", score=3),
            fact_judgment(fact_item, attempt_id="attempt-2", verdict="PASS"),
        ],
    }

    report = build_evaluation_report(records, _policy())

    assert report["evaluatedDimensions"] == [
        "fact_memory_consistency",
        "sequential_fit",
    ]
    assert len(report["scopes"]) == 2
    assert all(scope["qualityDecision"] == "HOLD" for scope in report["scopes"])
    assert report["productApproval"] == "NOT_EVALUATED"
    assert report["qualityDecision"] == "HOLD"


def test_report_rejects_identity_mismatch_instead_of_pooling_it() -> None:
    item = frozen_item(0)
    record = judgment(item, attempt_id="attempt-1")
    record["evidenceView"] = "OTHER_VIEW"
    record = identify_judgment(record)

    with pytest.raises(EvaluationReportError, match="judgment.evidenceView must match"):
        build_evaluation_report(
            {"frozenItems": [item], "judgments": [record]}, _policy()
        )


def test_unknown_lineage_and_unconfigured_uncertainty_are_visible() -> None:
    item = frozen_item(0, group_id=None, stratum=None)
    policy = _policy()
    policy["uncertainty"] = None

    scope = build_evaluation_report(
        {"frozenItems": [item], "judgments": [judgment(item, attempt_id="attempt-1")]},
        policy,
    )["scopes"][0]

    assert scope["lineage"] == {
        "knownIndependentFamilies": 0,
        "unknownLineageItems": 1,
        "knownSamplingStrata": [],
        "unknownSplitItems": 1,
    }
    assert scope["uncertainty"]["status"] == "NOT_ESTIMATED"
    assert scope["uncertainty"]["reasons"] == ["POLICY_NOT_PREDECLARED"]


def test_report_retains_denominators_by_conversation_length() -> None:
    items = [
        frozen_item(0, group_id="family-a"),
        frozen_item(2, group_id="family-b"),
        frozen_item(2, group_id="family-c"),
    ]
    records = [
        judgment(items[0], attempt_id="attempt-1", acceptability="BAD", score=1),
        judgment(items[1], attempt_id="attempt-2", acceptability="ACCEPTABLE", score=None),
    ]

    scope = build_evaluation_report(
        {"frozenItems": items, "judgments": records}, _policy()
    )["scopes"][0]

    assert scope["denominatorsByConversationLength"] == [
        {
            "conversationLengthTurns": 1,
            "frozenItems": 1,
            "eligible": 1,
            "acceptabilityResolved": 1,
            "acceptabilityUnresolved": 0,
            "gradeResolved": 1,
            "gradeUnresolvedAcceptable": 0,
            "notApplicable": 0,
        },
        {
            "conversationLengthTurns": 3,
            "frozenItems": 2,
            "eligible": 2,
            "acceptabilityResolved": 1,
            "acceptabilityUnresolved": 1,
            "gradeResolved": 0,
            "gradeUnresolvedAcceptable": 1,
            "notApplicable": 0,
        },
    ]


def test_distinct_snapshots_pool_when_the_declared_cohort_scope_matches() -> None:
    first = frozen_item(0, group_id="family-a")
    second = frozen_item(1, group_id="family-b")
    second["snapshot"]["contextCoverage"]["lineage"] = "synthetic-transcript-v2"
    second = identify_evaluation_item(second)

    report = build_evaluation_report(
        {
            "frozenItems": [first, second],
            "judgments": [
                judgment(first, attempt_id="attempt-1"),
                judgment(second, attempt_id="attempt-2"),
            ],
        },
        _policy(),
    )

    assert len(report["scopes"]) == 1
    assert report["scopes"][0]["scope"]["itemIds"] == sorted(
        [first["itemId"], second["itemId"]]
    )
    assert report["scopes"][0]["scope"]["snapshotIds"] == sorted(
        [first["snapshot"]["snapshotId"], second["snapshot"]["snapshotId"]]
    )

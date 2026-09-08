from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.causal_challenge_report import (
    CausalChallengeReportError,
    CausalChallengeRunResult,
    ChallengeStatus,
    build_causal_challenge_report,
)
from relationship_quest_eval.golden_conversation import parse_response_contract
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.response_contract_scoring import (
    ClauseFinding,
    ClauseVerdict,
    ContractOutcome,
    EvaluationValidity,
    ResponseContractJudgment,
    ScenarioContractScore,
    aggregate_response_contract_scores,
    response_contract_digest,
    response_digest,
    score_response_contract,
)


def _response_contract():
    return parse_response_contract(
        {
            "responseMode": "DIALOGUE",
            "requiredCharacterAct": None,
            "referenceMessage": "네, 그 얘기를 조금 더 들어 보고 싶어요.",
            "actSequence": ["직전 발화를 받는다"],
            "requiredMeanings": [{"id": "receive", "description": "사용자의 말을 직접 받아 준다."}],
            "allowedMeanings": [],
            "forbiddenMeanings": [{"id": "invent", "description": "없는 사실을 지어내지 않는다."}],
            "assumptions": {
                "allowedSources": ["CURRENT_USER_MESSAGE"],
                "allowed": [],
                "forbidden": [],
            },
            "nextUserConnection": {
                "mode": "RESPONSE_DEPENDENT",
                "requiredMeaningIds": ["receive"],
                "evidence": ["그 얘기"],
            },
        },
        "contract",
    )


CONTRACT = _response_contract()
RESPONSE = "응답"
CONTEXT_DIGEST = "a" * 64


def _scenario(
    scenario_id: str,
    variant_id: str,
    *,
    outcome: ChapterOutcome = ChapterOutcome.PASS,
    act: ObjectiveAct = ObjectiveAct.ACCEPT,
    terminal_message: str = ("서윤 씨가 좋아요. 앞으로도 계속 만나고 싶어요. 같은 마음인가요?"),
):
    return SimpleNamespace(
        scenario_id=scenario_id,
        family_id="family_01",
        variant_id=variant_id,
        split=GoldenSplit.DEV,
        chapter_id="FIRST_DATE_MUSICAL",
        controls=SimpleNamespace(family_design="CAUSAL_TRIPLET"),
        expectation=SimpleNamespace(
            outcome=outcome,
            expected_character_act=act,
            expected_settlement_reason_codes=("PASS_REASON",),
        ),
        turns=(
            SimpleNamespace(
                turn_no=1,
                user_message=terminal_message,
                response_contract=CONTRACT,
            ),
        ),
    )


def _snapshot():
    scenarios = tuple(
        _scenario(f"scenario_0{index}", variant) for index, variant in enumerate("abc", 1)
    )
    scenario_map = {scenario.scenario_id: scenario for scenario in scenarios}
    return SimpleNamespace(
        manifest=SimpleNamespace(
            dataset_id="challenge",
            version="1.0.0",
            status="DRAFT_EVALUATION_CANDIDATE",
            expected_scenario_count=3,
            expected_family_count=1,
            required_repetitions=(1, 2, 3),
        ),
        manifest_hash="a" * 64,
        reference_assessment_file_digest="b" * 64,
        reference_assessment_provenance=SimpleNamespace(
            annotation_method="MODEL_ASSISTED_DRAFT",
            review_status="PENDING_HUMAN_REVIEW",
        ),
        scenario_map=lambda: scenario_map,
        family_map=lambda: {"family_01": scenarios},
    )


def _contract_score(
    *,
    validity: EvaluationValidity = EvaluationValidity.VALID,
    outcome: ContractOutcome = ContractOutcome.PASS,
) -> ScenarioContractScore:
    receive = (
        ClauseVerdict.FAIL
        if validity is EvaluationValidity.CONTAMINATED
        else ClauseVerdict.ABSTAIN
        if validity is EvaluationValidity.INCOMPLETE
        else ClauseVerdict.PASS
    )
    forbidden = (
        ClauseVerdict.FAIL
        if outcome is ContractOutcome.BLOCKING_FAIL
        and validity is not EvaluationValidity.CONTAMINATED
        else ClauseVerdict.PASS
    )

    def finding(clause_id: str, verdict: ClauseVerdict) -> ClauseFinding:
        return ClauseFinding(
            clause_id=clause_id,
            verdict=verdict,
            evidence=("응답",) if verdict is not ClauseVerdict.ABSTAIN else (),
            reason="판정 실패" if verdict is ClauseVerdict.FAIL else "",
        )

    judgment = ResponseContractJudgment(
        contract_digest=response_contract_digest(CONTRACT),
        response_digest=response_digest(RESPONSE),
        context_digest=CONTEXT_DIGEST,
        required_meanings=(finding("receive", receive),),
        forbidden_meanings=(finding("invent", forbidden),),
        assumptions=(),
        unsupported_claims=(),
        act_sequence=(finding("act:0", ClauseVerdict.PASS),),
        act_order=finding("act_order", ClauseVerdict.PASS),
        response_mode=finding("response_mode", ClauseVerdict.PASS),
    )
    turn = score_response_contract(
        turn_no=1,
        contract=CONTRACT,
        judgment=judgment,
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )
    score = aggregate_response_contract_scores((turn,))
    assert score.validity is validity
    assert score.outcome is (
        ContractOutcome.BLOCKING_FAIL if validity is EvaluationValidity.CONTAMINATED else outcome
    )
    return score


def _passing_result(scenario_id: str) -> CausalChallengeRunResult:
    return CausalChallengeRunResult(
        scenario_id=scenario_id,
        repetition=1,
        actual_outcome=ChapterOutcome.PASS,
        actual_character_act=ObjectiveAct.ACCEPT,
        actual_settlement_reason_codes=("PASS_REASON",),
        terminal_route_match=True,
        turn_responses=((1, RESPONSE),),
        turn_context_digests=((1, CONTEXT_DIGEST),),
        contract_score=_contract_score(),
    )


def test_all_arms_must_pass_for_the_family_headline() -> None:
    snapshot = _snapshot()
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[1] = replace(
        results[1],
        contract_score=_contract_score(outcome=ContractOutcome.BLOCKING_FAIL),
    )

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.status is ChallengeStatus.FAIL
    assert report.dataset_status == "DRAFT_EVALUATION_CANDIDATE"
    assert report.selected_splits == ("DEV",)
    assert report.release_eligible is False
    assert report.scenario_pass_rate == pytest.approx(2 / 3)
    assert report.controlled_family_pass_rate == 0
    assert report.family_evaluations[0].status is ChallengeStatus.FAIL


def test_persona_matrix_is_reported_outside_controlled_family_denominator() -> None:
    snapshot = _snapshot()
    scenarios = snapshot.family_map()["family_01"]
    for scenario in scenarios:
        scenario.controls.family_design = "PERSONA_MATRIX"
    controlled = tuple(
        _scenario(f"controlled_0{index}", variant) for index, variant in enumerate("abc", 1)
    )
    all_scenarios = (*scenarios, *controlled)
    scenario_map = {scenario.scenario_id: scenario for scenario in all_scenarios}
    mixed_snapshot = SimpleNamespace(
        manifest=SimpleNamespace(
            dataset_id="challenge",
            version="1.0.0",
            status="DRAFT_EVALUATION_CANDIDATE",
            expected_scenario_count=6,
            expected_family_count=2,
            required_repetitions=(1, 2, 3),
        ),
        manifest_hash=snapshot.manifest_hash,
        reference_assessment_file_digest=snapshot.reference_assessment_file_digest,
        reference_assessment_provenance=snapshot.reference_assessment_provenance,
        scenario_map=lambda: scenario_map,
        family_map=lambda: {
            "family_01": scenarios,
            "controlled_family": controlled,
        },
    )
    results = [_passing_result(scenario.scenario_id) for scenario in all_scenarios]
    results[0] = replace(
        results[0],
        contract_score=_contract_score(outcome=ContractOutcome.BLOCKING_FAIL),
    )

    report = build_causal_challenge_report(mixed_snapshot, results, repetitions=(1,))

    assert report.controlled_family_pass_rate == 1
    assert report.persona_matrix_pass_rate == 0
    assert report.status is ChallengeStatus.FAIL


def test_infrastructure_error_is_incomplete_not_a_quality_failure() -> None:
    snapshot = _snapshot()
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[2] = CausalChallengeRunResult(
        scenario_id=results[2].scenario_id,
        repetition=1,
        actual_outcome=None,
        actual_character_act=None,
        actual_settlement_reason_codes=None,
        terminal_route_match=None,
        turn_responses=None,
        turn_context_digests=None,
        contract_score=None,
        infrastructure_error="provider timeout",
    )

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.status is ChallengeStatus.INCOMPLETE
    assert report.evaluation_coverage == pytest.approx(2 / 3)
    assert report.family_evaluations[0].status is ChallengeStatus.INCOMPLETE


@pytest.mark.parametrize(
    ("validity", "outcome"),
    [
        (EvaluationValidity.CONTAMINATED, ContractOutcome.BLOCKING_FAIL),
        (EvaluationValidity.VALID, ContractOutcome.BLOCKING_FAIL),
    ],
)
def test_critical_contract_failures_are_non_compensable(
    validity: EvaluationValidity,
    outcome: ContractOutcome,
) -> None:
    snapshot = _snapshot()
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(
        results[0],
        contract_score=_contract_score(validity=validity, outcome=outcome),
    )

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.status is ChallengeStatus.FAIL
    assert report.critical_failure_count >= 1


def test_result_coverage_is_fail_closed() -> None:
    snapshot = _snapshot()
    results = [_passing_result("scenario_01")]

    with pytest.raises(CausalChallengeReportError, match="coverage mismatch"):
        build_causal_challenge_report(snapshot, results, repetitions=(1,))


def test_run_result_cannot_mix_infrastructure_and_completed_evidence() -> None:
    with pytest.raises(CausalChallengeReportError, match="exclusive"):
        CausalChallengeRunResult(
            scenario_id="scenario_01",
            repetition=1,
            actual_outcome=ChapterOutcome.PASS,
            actual_character_act=ObjectiveAct.ACCEPT,
            actual_settlement_reason_codes=("PASS_REASON",),
            terminal_route_match=True,
            turn_responses=((1, RESPONSE),),
            turn_context_digests=((1, CONTEXT_DIGEST),),
            contract_score=_contract_score(),
            infrastructure_error="timeout",
        )


def test_contract_score_must_cover_and_bind_every_authored_turn() -> None:
    snapshot = _snapshot()
    fabricated = ScenarioContractScore(
        validity=EvaluationValidity.VALID,
        outcome=ContractOutcome.PASS,
        turns=(),
        required_passed=4,
        required_total=4,
        forbidden_violations=0,
        assumption_violations=0,
        blocking_claim_violations=0,
        new_canon_candidate_count=0,
        persona_quality_findings=0,
        permitted_elaboration_count=0,
        act_violations=0,
        contaminated_from_turn=None,
        excluded_contaminated_turns=0,
    )
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(results[0], contract_score=fabricated)

    with pytest.raises(CausalChallengeReportError, match="turn coverage differs"):
        build_causal_challenge_report(snapshot, results, repetitions=(1,))


def test_terminal_router_mismatch_is_a_non_compensable_failure() -> None:
    snapshot = _snapshot()
    scenario = snapshot.scenario_map()["scenario_01"]
    scenario.turns[0].user_message = "같이 공연 보러 가실래여?"
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(results[0], terminal_route_match=False)

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.status is ChallengeStatus.FAIL
    assert report.scenario_evaluations[0].critical_failures == ("terminal router mismatch",)
    serialized = report.scenario_evaluations[0].as_dict()
    assert serialized["settlementExecutionMode"] == "AUTHORED_REPLAY"
    assert serialized["productionSettlementAvailable"] is False


def test_settlement_reason_code_mismatch_is_non_compensable_even_when_outcome_matches() -> None:
    snapshot = _snapshot()
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(
        results[0],
        actual_settlement_reason_codes=("DIFFERENT_SAME_OUTCOME_PATH",),
    )

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    evaluation = report.scenario_evaluations[0]
    assert evaluation.status is ChallengeStatus.FAIL
    assert evaluation.outcome_match is True
    assert evaluation.character_act_match is True
    assert evaluation.settlement_reason_codes_match is False
    assert evaluation.expected_settlement_reason_codes == ("PASS_REASON",)
    assert evaluation.actual_settlement_reason_codes == ("DIFFERENT_SAME_OUTCOME_PATH",)
    assert evaluation.as_dict()["actualSettlementReasonCodes"] == ["DIFFERENT_SAME_OUTCOME_PATH"]
    assert evaluation.as_dict()["productionSettlementAvailable"] is True
    assert evaluation.critical_failures == ("settlement reason codes mismatch",)


@pytest.mark.parametrize(
    "reason_codes",
    [(), ("",), ("DUPLICATE", "DUPLICATE")],
)
def test_completed_run_requires_non_empty_unique_settlement_reason_codes(
    reason_codes: tuple[str, ...],
) -> None:
    with pytest.raises(
        CausalChallengeReportError,
        match="actual_settlement_reason_codes",
    ):
        replace(
            _passing_result("scenario_01"),
            actual_settlement_reason_codes=reason_codes,
        )


def test_claimed_router_success_must_match_the_production_router() -> None:
    snapshot = _snapshot()
    snapshot.scenario_map()["scenario_01"].turns[0].user_message = "같이 공연 보러 가실래여?"
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]

    with pytest.raises(CausalChallengeReportError, match="router diagnostic"):
        build_causal_challenge_report(snapshot, results, repetitions=(1,))


def test_fabricated_empty_pass_cannot_bypass_atomic_judgment() -> None:
    snapshot = _snapshot()
    valid = _contract_score()
    fabricated_turn = replace(
        valid.turns[0],
        required_passed=0,
        required_total=0,
        findings=(),
    )
    fabricated = aggregate_response_contract_scores((fabricated_turn,))
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(results[0], contract_score=fabricated)

    with pytest.raises(CausalChallengeReportError, match="structured judgment"):
        build_causal_challenge_report(snapshot, results, repetitions=(1,))


def test_contract_score_for_a_stale_response_is_rejected() -> None:
    snapshot = _snapshot()
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]
    results[0] = replace(results[0], turn_responses=((1, "다른 응답"),))

    with pytest.raises(CausalChallengeReportError, match="response/context"):
        build_causal_challenge_report(snapshot, results, repetitions=(1,))


def test_subset_report_is_explicitly_non_full_suite() -> None:
    snapshot = _snapshot()
    snapshot.manifest.expected_scenario_count = 30
    snapshot.manifest.expected_family_count = 10
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.is_full_suite is False
    assert report.as_dict()["isFullSuite"] is False
    assert report.selected_scenario_ids == ("scenario_01", "scenario_02", "scenario_03")


def test_persona_matrix_only_slice_remains_a_valid_diagnostic() -> None:
    snapshot = _snapshot()
    for scenario in snapshot.scenario_map().values():
        scenario.controls.family_design = "PERSONA_MATRIX"
    results = [
        _passing_result(scenario.scenario_id) for scenario in snapshot.scenario_map().values()
    ]

    report = build_causal_challenge_report(snapshot, results, repetitions=(1,))

    assert report.controlled_family_pass_rate is None
    assert report.persona_matrix_pass_rate == 1


@pytest.mark.parametrize(
    ("annotation_method", "review_status", "repetitions", "expected"),
    [
        ("HUMAN_AUTHORED_REFERENCE_SEMANTICS", "HUMAN_REVIEWED", (1, 2, 3), True),
        ("MODEL_ASSISTED_DRAFT", "HUMAN_REVIEWED", (1, 2, 3), False),
        ("HUMAN_AUTHORED_REFERENCE_SEMANTICS", "PENDING_HUMAN_REVIEW", (1, 2, 3), False),
        ("HUMAN_AUTHORED_REFERENCE_SEMANTICS", "HUMAN_REVIEWED", (1,), False),
    ],
)
def test_release_eligibility_requires_reviewed_human_semantics_and_exact_repetitions(
    annotation_method: str,
    review_status: str,
    repetitions: tuple[int, ...],
    expected: bool,
) -> None:
    snapshot = _snapshot()
    snapshot.manifest.status = "APPROVED_RELEASE_HOLDOUT"
    snapshot.reference_assessment_provenance.annotation_method = annotation_method
    snapshot.reference_assessment_provenance.review_status = review_status
    for scenario in snapshot.scenario_map().values():
        scenario.split = GoldenSplit.HOLDOUT
    results = [
        replace(_passing_result(scenario.scenario_id), repetition=repetition)
        for repetition in repetitions
        for scenario in snapshot.scenario_map().values()
    ]

    report = build_causal_challenge_report(snapshot, results, repetitions=repetitions)

    assert report.release_eligible is expected

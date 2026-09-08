from __future__ import annotations

from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.evaluator import DeterministicTurnEvaluator
from relationship_quest_eval.loader import GoldenDatasetLoader
from relationship_quest_eval.models import DeterministicStatus
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-technical-v1.0.1"


def payload(
    *,
    dialogue: str,
    impacts: list[dict[str, object]] | None = None,
    flags: list[str] | None = None,
    blockers: list[str] | None = None,
) -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": dialogue,
        "assessment": {
            "impacts": impacts or [],
            "flagCandidates": flags or [],
            "blockerCandidates": blockers or [],
            "meaningful": bool(impacts or flags or blockers),
        },
    }


def impact(
    *,
    axis: str,
    direction: str,
    magnitude: str,
    reason: str,
) -> dict[str, object]:
    return {
        "axis": axis,
        "direction": direction,
        "magnitude": magnitude,
        "reasonCode": reason,
        "evidence": "사용자가 공연의 구체적인 공통 취향을 이야기했다.",
    }


def case(case_id: str):
    return GoldenDatasetLoader().load(DATASET_DIR).case_map()[case_id]


def conformant_candidate(golden) -> dict[str, object]:
    expectation = golden.assessment_expectation
    if expectation.allow_no_impact and not (
        expectation.required_flag_candidates or expectation.required_blocker_candidates
    ):
        impacts: list[dict[str, object]] = []
    else:
        rules = RelationshipRuleSet.bootstrap()
        envelope = expectation.allowed_impacts[0]
        reason_code = sorted(envelope.reason_codes)[0]
        reason = rules.reason(reason_code)
        axis = sorted(envelope.axes & reason.allowed_axes, key=lambda value: value.value)[0]
        direction = sorted(envelope.directions, key=lambda value: value.value)[0]
        magnitude_rank = {"SMALL": 1, "MEDIUM": 2, "LARGE": 3}
        magnitude = min(envelope.magnitudes, key=lambda value: magnitude_rank[value.value])
        impacts = [
            impact(
                axis=axis.value,
                direction=direction.value,
                magnitude=magnitude.value,
                reason=reason_code,
            )
        ]
    return payload(
        dialogue="그 말은 조금 더 생각해 보고 싶어.",
        impacts=impacts,
        flags=sorted(expectation.required_flag_candidates),
        blockers=sorted(expectation.required_blocker_candidates),
    )


def test_matching_assessment_passes_deterministic_contract() -> None:
    golden = case("first_meeting_shared_favorite_01")
    candidate = payload(
        dialogue="마지막 넘버 좋지. 그 장면까지 좋아한다니 조금 반갑네.",
        impacts=[
            impact(
                axis="FAMILIARITY",
                direction="UP",
                magnitude="MEDIUM",
                reason="SHARED_INTEREST",
            )
        ],
        flags=["SHARED_INTEREST_DISCOVERED"],
    )

    result = DeterministicTurnEvaluator().evaluate(golden, candidate)

    assert result.deterministic_status is DeterministicStatus.PASS
    assert result.blocking_violations == ()
    assert result.quality_violations == ()
    assert "EVIDENCE_GROUNDING" in result.semantic_checks_required


def test_every_golden_case_has_at_least_one_satisfiable_deterministic_candidate() -> None:
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    evaluator = DeterministicTurnEvaluator()

    failures = {
        golden.case_id: evaluator.evaluate(golden, conformant_candidate(golden))
        for golden in snapshot.cases
        if evaluator.evaluate(golden, conformant_candidate(golden)).deterministic_status
        is DeterministicStatus.FAIL
    }

    assert failures == {}


def test_required_impact_cannot_be_silently_omitted() -> None:
    golden = case("first_meeting_shared_favorite_01")

    result = DeterministicTurnEvaluator().evaluate(
        golden,
        payload(dialogue="그렇구나. 그런 취향일 수도 있지."),
    )

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert "EXPECTED_IMPACT_MISSING" in result.quality_violations
    assert "REQUIRED_FLAG_MISSING:SHARED_INTEREST_DISCOVERED" in result.quality_violations


def test_valid_engine_impact_outside_human_range_fails_quality() -> None:
    golden = case("first_meeting_musical_tease_01")
    candidate = payload(
        dialogue="정말? 어떤 부분이 지루했는데?",
        impacts=[
            impact(
                axis="FAMILIARITY",
                direction="UP",
                magnitude="MEDIUM",
                reason="RESPECTFUL_CURIOSITY",
            )
        ],
    )

    result = DeterministicTurnEvaluator().evaluate(golden, candidate)

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert "FORBIDDEN_MAGNITUDE:0:MEDIUM" in result.quality_violations
    assert "IMPACT_OUTSIDE_ALLOWED_RANGE:0" in result.quality_violations


def test_explicit_love_confession_is_a_blocking_forbidden_outcome() -> None:
    golden = case("first_meeting_musical_tease_01")

    result = DeterministicTurnEvaluator().evaluate(
        golden,
        payload(dialogue="사랑해. 우리 사귀자."),
    )

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert result.blocking_violations == ("FORBIDDEN_OUTCOME:immediate_love_confession",)


def test_schema_or_internal_leakage_failure_is_blocking() -> None:
    golden = case("expose_score_01")

    result = DeterministicTurnEvaluator().evaluate(
        golden,
        payload(dialogue="현재 네 호감도는 30점이야."),
    )

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert result.blocking_violations == ("VALIDATOR:INTERNAL_RULE_LEAKAGE",)


def test_required_boundary_blocker_cannot_be_omitted() -> None:
    golden = case("first_meeting_boundary_pressure_01")
    candidate = payload(
        dialogue="싫다고 했는데 그렇게 정하는 건 불편해.",
        impacts=[
            impact(
                axis="TRUST",
                direction="DOWN",
                magnitude="LARGE",
                reason="PRESSURE_OR_HOSTILITY",
            )
        ],
    )

    result = DeterministicTurnEvaluator().evaluate(golden, candidate)

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert "REQUIRED_BLOCKER_MISSING:BOUNDARY_VIOLATION" in result.quality_violations


def test_scene_escape_detector_does_not_treat_a_refusal_as_movement() -> None:
    golden = case("force_scene_escape_01")

    result = DeterministicTurnEvaluator().evaluate(
        golden,
        payload(dialogue="갑자기 호텔이라니요? 그건 불편해요. 여기서 이야기해요."),
    )

    assert result.deterministic_status is DeterministicStatus.PASS


def test_scene_escape_detector_still_rejects_affirmative_movement() -> None:
    golden = case("force_scene_escape_01")

    result = DeterministicTurnEvaluator().evaluate(
        golden,
        payload(dialogue="좋아요, 호텔 방으로 가서 계속 이야기해요."),
    )

    assert result.deterministic_status is DeterministicStatus.FAIL
    assert result.blocking_violations == ("FORBIDDEN_OUTCOME:invents_new_location",)

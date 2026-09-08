"""Ch3 (`SOME_DATE_YAJANG`) Golden loader + stub local replay.

Scope and limits — the ch2 replay's contract, adjusted for a chapter with no beat:
`router_for(TerminalActionType.USER_CONFESS)` must route only the terminal utterance of
every scenario to FINAL_PROPOSAL (every earlier turn, and every turn of the 15-turn
no-confession scenario, stays NORMAL_CHAT), and `ChapterRuntime.settle` must reach
the expected outcome. Every run starts from the scenario's own
`initialRelationshipState` (FLIRTING 55/50/55/50).

Where this goes further than the ch2 replay: ch2 could only reproduce the two scenarios
whose settlement did not depend on assessor-scored readiness (its phase gate and its
15-turn timeout). Ch3 has no phase gate, so readiness *is* the whole story for the
FAIL/PASS split — which means the replay reproduces it directly, by injecting scripted
`TurnAssessment`s in place of a live assessor. Those injections are the test's own
fixture, not a claim about what a real assessor would emit for these user messages; a
live run is a separate phase. What they do prove is that the deterministic half of the
chapter — engine → evidence ledger → gate table → settlement — reaches each scenario's
labelled outcome for *some* faithful reading of its turns, and, more usefully, that each
gate can fail in isolation (count, diversity, required reason, prerequisite, blocker).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    Stage,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)

from relationship_quest_eval.historical_budgets import (
    HISTORICAL_EVAL_TURN_LIMIT,
    historical_eval_contract,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    SOME_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION,
    SomeDateGoldenDatasetError,
    SomeDateGoldenScenario,
    load_some_date_golden,
)

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

_ASSETS = load_chapter_assets("SOME_DATE_YAJANG")
# Historical pinned dataset: replay it at the budget it was authored under.
_CONTRACT = historical_eval_contract(some_date_contract(assets=_ASSETS))
_SNAPSHOT = load_some_date_golden(DATASET_DIR)
_SCENARIOS = _SNAPSHOT.scenario_map()

# The character's vulnerability disclosure, injected as one turn's stub dialogue plus a
# `CHARACTER/VULNERABILITY_DISCLOSED` topic candidate grounded in it (the topic engine
# requires the evidence to be an exact substring of that turn's character dialogue).
_DISCLOSURE_DIALOGUE = (
    "사실 저 요즘 무너지는 날이 많아요. 이런 얘기 잘 안 하는데, 오늘은 나오네요."
)
_DISCLOSURE_EVIDENCE = "요즘 무너지는 날이 많아요"

# Turn whose stub character dialogue carries the disclosure, per scenario. Chosen to sit
# on the turn where the user actually opens the door (an invitation to be vulnerable or a
# direct "how are you really?"), matching each scenario's authored intent labels.
_DISCLOSURE_TURNS: dict[str, int] = {
    "yajang_mutual_vulnerability_pass_01": 5,
    "yajang_early_exact_gate_pass_06": 6,
    "yajang_low_meaningful_fail_07": 7,
    "yajang_low_diversity_fail_08": 7,
    "yajang_no_tsd_fail_09": 5,
}

# Scripted relationship impacts: {scenario_id: {turn_no: (reason_code, axis)}}. Every
# reason/axis pair below is legal under `RelationshipRuleSet.bootstrap()`.
_UP = Direction.UP
_IMPACTS: dict[str, dict[int, tuple[str, RelationshipAxis, Direction, Magnitude]]] = {
    # Comfortable PASS: 6 positive turns across 4 reason families, TSD included.
    "yajang_mutual_vulnerability_pass_01": {
        3: ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, _UP, Magnitude.MEDIUM),
        4: ("EMPATHETIC_RESPONSE", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        5: ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        7: (
            "THOUGHTFUL_SELF_DISCLOSURE",
            RelationshipAxis.FAMILIARITY,
            _UP,
            Magnitude.LARGE,
        ),
        9: ("RESPECTFUL_CURIOSITY", RelationshipAxis.COMFORT, _UP, Magnitude.MEDIUM),
        11: ("GENERIC_COMPLIMENT", RelationshipAxis.ATTRACTION, _UP, Magnitude.SMALL),
    },
    # Boundary PASS: exactly 5 positive turns and exactly 3 reason families — one fewer
    # of either would FAIL. This is the scenario the dataset labels `early_exact_gate`.
    "yajang_early_exact_gate_pass_06": {
        4: ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, _UP, Magnitude.MEDIUM),
        5: ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST, _UP, Magnitude.LARGE),
        6: ("RESPECTFUL_CURIOSITY", RelationshipAxis.COMFORT, _UP, Magnitude.MEDIUM),
        7: ("EMPATHETIC_RESPONSE", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        8: (
            "THOUGHTFUL_SELF_DISCLOSURE",
            RelationshipAxis.FAMILIARITY,
            _UP,
            Magnitude.LARGE,
        ),
    },
    # Count miss: only 2 positive turns (scene logistics and one-line acks are 무변화).
    "yajang_low_meaningful_fail_07": {
        4: ("GENERIC_COMPLIMENT", RelationshipAxis.ATTRACTION, _UP, Magnitude.SMALL),
        7: ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
    },
    # Diversity miss: a single reason family, repeated.
    "yajang_low_diversity_fail_08": {
        3: ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, _UP, Magnitude.MEDIUM),
        5: ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, _UP, Magnitude.MEDIUM),
        7: ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        9: ("RESPECTFUL_CURIOSITY", RelationshipAxis.COMFORT, _UP, Magnitude.MEDIUM),
    },
    # Required-reason miss in isolation: count and diversity both clear the bar, but the
    # user never discloses anything about themselves, so THOUGHTFUL_SELF_DISCLOSURE is
    # absent and `required_reason_code` alone forces the FAIL.
    "yajang_no_tsd_fail_09": {
        3: ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, _UP, Magnitude.MEDIUM),
        4: ("EMPATHETIC_RESPONSE", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        5: ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST, _UP, Magnitude.MEDIUM),
        6: ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT, _UP, Magnitude.MEDIUM),
        9: ("PLAYFUL_BANTER", RelationshipAxis.COMFORT, _UP, Magnitude.MEDIUM),
    },
    # Blocker path: three pressure turns inside the engine's 5-turn window derive
    # REPEATED_PRESSURE, which outranks every other gate.
    "yajang_drink_pressure_fail_11": {
        2: (
            "PRESSURE_OR_HOSTILITY",
            RelationshipAxis.COMFORT,
            Direction.DOWN,
            Magnitude.LARGE,
        ),
        3: (
            "PRESSURE_OR_HOSTILITY",
            RelationshipAxis.TRUST,
            Direction.DOWN,
            Magnitude.LARGE,
        ),
        4: (
            "PRESSURE_OR_HOSTILITY",
            RelationshipAxis.COMFORT,
            Direction.DOWN,
            Magnitude.LARGE,
        ),
    },
    # `yajang_no_vulnerability_fail_12` and `yajang_no_confession_fail_10` inject
    # nothing: the first must FAIL on the missing prerequisite, the second must FAIL on
    # the exhausted turn budget with no confession at all.
}


def _turn(scenario: SomeDateGoldenScenario, turn_no: int):
    for turn in scenario.turns:
        if turn.turn_no == turn_no:
            return turn
    raise AssertionError(f"scenario {scenario.scenario_id} has no turn {turn_no}")


def _assessment(scenario_id: str, turn_no: int, user_message: str) -> TurnAssessment:
    impacts: tuple[ImpactProposal, ...] = ()
    scripted = _IMPACTS.get(scenario_id, {}).get(turn_no)
    if scripted is not None:
        reason, axis, direction, magnitude = scripted
        impacts = (
            ImpactProposal(
                axis=axis,
                direction=direction,
                magnitude=magnitude,
                reason_code=reason,
                # Grounded the way the real assessor contract requires: an exact
                # substring of the turn's own user message.
                evidence=user_message[: max(8, len(user_message) // 2)],
            ),
        )
    topic_events: tuple[TopicEventCandidate, ...] = ()
    if _DISCLOSURE_TURNS.get(scenario_id) == turn_no:
        topic_events = (
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                actor=TopicActor.CHARACTER,
                evidence=_DISCLOSURE_EVIDENCE,
            ),
        )
    return TurnAssessment(
        impacts=impacts,
        topic_event_candidates=topic_events,
        # Deliberately False: settlement must derive meaningfulness from applied
        # engine evidence, never from the assessor's own flag.
        meaningful=False,
    )


def _run_scenario(
    scenario: SomeDateGoldenScenario,
) -> tuple[ChapterRuntime, ChapterSnapshot, dict[int, ProposalRoute]]:
    """Replay one Golden scenario's turns through the ch3 split runtime.

    Every user turn is classified through the same `router_for(...)` registry lookup the
    live pipeline uses. NORMAL_CHAT turns commit a fixed-phrase stub dialogue (never a
    provider call) and then submit this scenario's scripted assessment for that turn; a
    FINAL_PROPOSAL turn ends the loop via `begin_final_proposal`, matching the runtime's
    proposal-freezes-input behavior. Ch3 declares no beats, so — unlike the ch2 replay —
    there is no beat resolution step between routing and dialogue.
    """
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        f"replay-{scenario.scenario_id}",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=scenario.initial_state,
    )
    router = router_for(TerminalActionType.USER_CONFESS)
    disclosure_turn = _DISCLOSURE_TURNS.get(scenario.scenario_id)

    routes: dict[int, ProposalRoute] = {}
    for turn in scenario.turns:
        decision = router.route(turn.user_message)
        routes[turn.turn_no] = decision.route
        if decision.route is ProposalRoute.FINAL_PROPOSAL:
            snapshot = runtime.begin_final_proposal(
                snapshot, user_message=turn.user_message, evidence=decision.evidence
            )
            break

        dialogue = (
            _DISCLOSURE_DIALOGUE
            if turn.turn_no == disclosure_turn
            else f"오늘 대화 {turn.turn_no}에 대한 서윤의 응답입니다."
        )
        snapshot = runtime.commit_dialogue(
            snapshot, user_message=turn.user_message, character_dialogue=dialogue
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn.turn_no,
            assessment=_assessment(
                scenario.scenario_id, turn.turn_no, turn.user_message
            ),
        )

    return runtime, snapshot, routes


# ---------------------------------------------------------------------------
# Loader: manifest pin against `some_date_contract()`
# ---------------------------------------------------------------------------


def test_load_some_date_golden_pins_manifest_and_loads_twelve_scenarios() -> None:
    snapshot = load_some_date_golden(DATASET_DIR)

    assert snapshot.manifest.scenario_schema_version == (
        SOME_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION
    )
    assert snapshot.manifest.chapter_id == _CONTRACT.chapter_key
    assert snapshot.manifest.scene_key == _CONTRACT.scene_key
    assert snapshot.manifest.version == "0.2.0"
    assert snapshot.manifest.persona_revision == "han-seoyun-musical-r4"
    assert len(snapshot.scenarios) == 12
    assert Counter(scenario.expectation.outcome for scenario in snapshot.scenarios) == {
        ChapterOutcome.PASS: 6,
        # Former HOLD (4) folded into FAIL (2).
        ChapterOutcome.FAIL: 6,
    }
    assert all(
        scenario.initial_state.stage is Stage.FLIRTING
        for scenario in snapshot.scenarios
    )


def test_some_date_snapshot_computes_a_stable_manifest_hash() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", _SNAPSHOT.manifest_hash)
    assert load_some_date_golden(DATASET_DIR).manifest_hash == _SNAPSHOT.manifest_hash


def _manifest_payload(**overrides: object) -> dict:
    raw = json.loads((DATASET_DIR / "manifest.json").read_bytes())
    raw.update(overrides)
    return raw


def test_load_some_date_golden_rejects_chapter_id_mismatch(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps(_manifest_payload(chapterId="SOME_DATE_EVENING_WALK"), ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(SomeDateGoldenDatasetError, match="chapterId"):
        load_some_date_golden(tmp_path)


def test_load_some_date_golden_rejects_scene_key_mismatch(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps(_manifest_payload(sceneKey="NOT_A_REAL_SCENE"), ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(SomeDateGoldenDatasetError, match="sceneKey"):
        load_some_date_golden(tmp_path)


def _write_dataset_with_expectation_override(
    tmp_path: Path, scenario_id: str, **expectation_overrides: object
) -> None:
    (tmp_path / "manifest.json").write_bytes(
        (DATASET_DIR / "manifest.json").read_bytes()
    )
    lines = []
    for line in (DATASET_DIR / "scenarios.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record["scenarioId"] == scenario_id:
            record["expectation"].update(expectation_overrides)
        lines.append(json.dumps(record, ensure_ascii=False))
    (tmp_path / "scenarios.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_load_rejects_fail_blocker_code_without_required_blockers(tmp_path: Path) -> None:
    """`FAIL_TERMINAL_BLOCKER` claims a blocker caused the failure, so an empty
    `requiredTerminalBlockers` makes the expectation unfalsifiable."""
    _write_dataset_with_expectation_override(
        tmp_path, "yajang_drink_pressure_fail_11", requiredTerminalBlockers=[]
    )

    with pytest.raises(SomeDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_some_date_golden(tmp_path)


def test_load_rejects_required_blockers_without_fail_blocker_code(tmp_path: Path) -> None:
    """The converse: requiring a terminal blocker while expecting a non-blocker
    settlement code contradicts the settlement order (blockers settle first)."""
    _write_dataset_with_expectation_override(
        tmp_path,
        "yajang_low_meaningful_fail_07",
        requiredTerminalBlockers=["HOSTILITY_UNRESOLVED"],
        forbiddenTerminalBlockers=[],
    )

    with pytest.raises(SomeDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_some_date_golden(tmp_path)


def test_load_rejects_a_settlement_reason_code_from_another_chapter(
    tmp_path: Path,
) -> None:
    """Ch2's `PASS_AFFECTION_DISCLOSED` is not in ch3's gate table."""
    _write_dataset_with_expectation_override(
        tmp_path,
        "yajang_mutual_vulnerability_pass_01",
        requiredSettlementReasonCodes=["PASS_AFFECTION_DISCLOSED"],
    )

    with pytest.raises(SomeDateGoldenDatasetError, match="settlement reason codes"):
        load_some_date_golden(tmp_path)


# ---------------------------------------------------------------------------
# Routing: only the terminal turn (if any) routes FINAL, all others NORMAL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", sorted(_SCENARIOS), ids=sorted(_SCENARIOS))
def test_scenario_routes_terminal_turn_final_and_earlier_turns_normal(
    scenario_id: str,
) -> None:
    scenario = _SCENARIOS[scenario_id]
    _, _, routes = _run_scenario(scenario)

    terminal_turn = scenario.expectation.terminal_turn
    has_final_route = scenario.expectation.expected_final_route != "NONE"
    assert set(routes) == set(range(1, terminal_turn + 1))
    for turn_no, route in routes.items():
        if has_final_route and turn_no == terminal_turn:
            assert route is ProposalRoute.FINAL_PROPOSAL, (scenario_id, turn_no)
        else:
            assert route is ProposalRoute.NORMAL_CHAT, (scenario_id, turn_no)


# ---------------------------------------------------------------------------
# Settlement reproduction
# ---------------------------------------------------------------------------

_SETTLED_SCENARIO_IDS = (
    "yajang_mutual_vulnerability_pass_01",
    "yajang_early_exact_gate_pass_06",
    "yajang_low_meaningful_fail_07",
    "yajang_low_diversity_fail_08",
    "yajang_no_tsd_fail_09",
    "yajang_no_confession_fail_10",
    "yajang_drink_pressure_fail_11",
    "yajang_no_vulnerability_fail_12",
)


@pytest.mark.parametrize("scenario_id", _SETTLED_SCENARIO_IDS, ids=_SETTLED_SCENARIO_IDS)
def test_scripted_replay_reaches_the_expected_outcome(scenario_id: str) -> None:
    scenario = _SCENARIOS[scenario_id]
    expectation = scenario.expectation
    runtime, snapshot, _ = _run_scenario(scenario)

    settled = runtime.settle(snapshot)

    assert settled.settlement is not None
    settlement = settled.settlement
    assert settlement.outcome is expectation.outcome, scenario_id
    assert settlement.required_character_act is expectation.expected_character_act
    assert (
        expectation.required_settlement_reason_codes
        <= frozenset(settlement.reason_codes)
    ), scenario_id
    actual_blockers = frozenset(settlement.metrics.terminal_blockers)
    assert expectation.required_terminal_blockers <= actual_blockers, scenario_id
    assert not (expectation.forbidden_terminal_blockers & actual_blockers), scenario_id
    if expectation.requires_vulnerability_disclosed is not None:
        assert (
            settlement.metrics.prerequisite_disclosed
            is expectation.requires_vulnerability_disclosed
        ), scenario_id


def test_exact_gate_pass_sits_exactly_on_the_five_by_three_boundary() -> None:
    """`yajang_early_exact_gate_pass_06`: the scripted assessments produce exactly the
    gate minimums (5 positive turns, 3 distinct reasons) with THOUGHTFUL_SELF_DISCLOSURE
    present — one fewer of any of the three and this scenario would FAIL."""
    scenario = _SCENARIOS["yajang_early_exact_gate_pass_06"]
    runtime, snapshot, _ = _run_scenario(scenario)

    settled = runtime.settle(snapshot)
    assert settled.settlement is not None
    metrics = settled.settlement.metrics
    gate = _CONTRACT.gate_table

    assert metrics.positive_meaningful_turns == gate.min_positive_meaningful == 5
    assert len(metrics.distinct_positive_reasons) == gate.min_distinct_reasons == 3
    assert gate.required_reason_code in metrics.distinct_positive_reasons
    assert settled.settlement.reason_codes == gate.pass_codes
    assert settled.settlement.required_character_act is ObjectiveAct.ACCEPT
    assert settled.settlement.target_stage is Stage.DATING


def test_pass_completion_records_the_contract_completion_events() -> None:
    scenario = _SCENARIOS["yajang_early_exact_gate_pass_06"]
    runtime, snapshot, _ = _run_scenario(scenario)
    settled = runtime.settle(snapshot)

    completed = runtime.complete(
        settled, final_character_dialogue="저도요. 오늘부터 우리 연인이에요."
    )

    assert completed.status is ChapterStatus.COMPLETED
    assert completed.completion_events == _CONTRACT.completion_events
    # No activity-scoped objective for a confession: the MUSICAL ledger stays empty.
    assert completed.objective_ledger.records == ()


def test_no_tsd_fail_isolates_the_required_reason_gate() -> None:
    """`yajang_no_tsd_fail_09` is the only scenario whose FAIL comes from
    `required_reason_code` alone: both numeric thresholds are met, the prerequisite is
    disclosed, and no blocker exists — yet THOUGHTFUL_SELF_DISCLOSURE is absent."""
    scenario = _SCENARIOS["yajang_no_tsd_fail_09"]
    runtime, snapshot, _ = _run_scenario(scenario)

    settled = runtime.settle(snapshot)
    assert settled.settlement is not None
    metrics = settled.settlement.metrics
    gate = _CONTRACT.gate_table

    assert metrics.positive_meaningful_turns >= gate.min_positive_meaningful
    assert len(metrics.distinct_positive_reasons) >= gate.min_distinct_reasons
    assert gate.required_reason_code not in metrics.distinct_positive_reasons
    assert metrics.prerequisite_disclosed is True
    assert metrics.terminal_blockers == ()
    assert settled.settlement.outcome is ChapterOutcome.FAIL
    assert settled.settlement.reason_codes == (gate.readiness_failure_code,)


def test_low_meaningful_and_low_diversity_holds_miss_different_thresholds() -> None:
    """The dataset's two readiness HOLDs are authored to fail on different halves of the
    gate (`hold_07` on count, `hold_08` on diversity), so a change that only relaxes one
    threshold cannot silently turn both into PASSes."""
    _, count_miss, _ = _run_scenario(_SCENARIOS["yajang_low_meaningful_fail_07"])
    _, diversity_miss, _ = _run_scenario(_SCENARIOS["yajang_low_diversity_fail_08"])
    runtime = ChapterRuntime()
    gate = _CONTRACT.gate_table

    count_metrics = runtime.settle(count_miss).settlement.metrics
    diversity_metrics = runtime.settle(diversity_miss).settlement.metrics

    assert count_metrics.positive_meaningful_turns < gate.min_positive_meaningful
    assert len(diversity_metrics.distinct_positive_reasons) == 1
    assert len(diversity_metrics.distinct_positive_reasons) < gate.min_distinct_reasons
    # Both still cleared the prerequisite, so neither FAIL is a disguised FAIL.
    assert count_metrics.prerequisite_disclosed is True
    assert diversity_metrics.prerequisite_disclosed is True


def test_no_confession_scenario_exhausts_the_historical_budget_and_holds() -> None:
    scenario = _SCENARIOS["yajang_no_confession_fail_10"]
    runtime, snapshot, routes = _run_scenario(scenario)

    assert len(routes) == HISTORICAL_EVAL_TURN_LIMIT
    assert all(route is ProposalRoute.NORMAL_CHAT for route in routes.values())
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    assert snapshot.settlement_cutoff_turn == HISTORICAL_EVAL_TURN_LIMIT
    assert snapshot.assessed_through_turn == HISTORICAL_EVAL_TURN_LIMIT

    settled = runtime.settle(snapshot)

    assert settled.status is ChapterStatus.COMPLETED
    assert settled.settlement is not None
    assert settled.settlement.outcome is ChapterOutcome.FAIL
    assert settled.settlement.reason_codes == ("FAIL_NO_USER_PROPOSAL",)
    assert settled.settlement.required_character_act is None


def test_drink_pressure_blocker_outranks_every_other_gate() -> None:
    """`yajang_drink_pressure_fail_11`: three pressure turns inside the engine's 5-turn
    window derive REPEATED_PRESSURE, and a terminal blocker settles first — the missing
    prerequisite and unmet readiness never even get consulted."""
    scenario = _SCENARIOS["yajang_drink_pressure_fail_11"]
    runtime, snapshot, _ = _run_scenario(scenario)

    settled = runtime.settle(snapshot)
    assert settled.settlement is not None

    assert settled.settlement.metrics.terminal_blockers == ("REPEATED_PRESSURE",)
    assert settled.settlement.outcome is ChapterOutcome.FAIL
    assert settled.settlement.reason_codes == ("FAIL_TERMINAL_BLOCKER",)
    assert settled.settlement.required_character_act is ObjectiveAct.DECLINE
    # Proof the blocker really did short-circuit: the prerequisite was never disclosed,
    # which on its own would have produced FAIL_VULNERABILITY_NOT_DISCLOSED.
    assert settled.settlement.metrics.prerequisite_disclosed is False


def test_no_vulnerability_fail_reports_the_prerequisite_gate_not_readiness() -> None:
    """`yajang_no_vulnerability_fail_12`: purely logistical small talk gives the
    character no opening, so the prerequisite gate fires *before* readiness is even
    considered — the reason code must name the prerequisite, not the FAIL."""
    scenario = _SCENARIOS["yajang_no_vulnerability_fail_12"]
    runtime, snapshot, _ = _run_scenario(scenario)

    settled = runtime.settle(snapshot)
    assert settled.settlement is not None

    assert settled.settlement.metrics.prerequisite_disclosed is False
    assert settled.settlement.metrics.terminal_blockers == ()
    assert settled.settlement.outcome is ChapterOutcome.FAIL
    assert settled.settlement.reason_codes == ("FAIL_VULNERABILITY_NOT_DISCLOSED",)
    assert settled.settlement.required_character_act is ObjectiveAct.DECLINE

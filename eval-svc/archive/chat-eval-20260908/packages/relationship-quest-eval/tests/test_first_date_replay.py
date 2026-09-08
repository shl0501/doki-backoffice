"""Ch2 (`FIRST_DATE_MUSICAL`) Golden loader + stub local replay.

Scope and limits (per the task brief): this replay proves the split runtime's
**structural** behavior for ch2 end to end without any live provider call —
`router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)` routes only the terminal
utterance of every scenario to FINAL_PROPOSAL (every earlier turn, and every turn of the
15-turn no-proposal scenario, stays NORMAL_CHAT); and `ChapterRuntime.settle` reaches
the expected outcome for the early-readiness and 15-turn no-proposal failures. Every
run starts from the scenario's own `initialRelationshipState` (ACQUAINTANCE
35/30/35/30), not a ch1 STRANGER
default — `ChapterRuntime.start` now validates entry stage against
`contract.entry_stage`, not the legacy `CoreChapterTemplate.bootstrap()`.

What this replay explicitly does **not** reproduce: the relationship-readiness gate
(`minimumPositiveMeaningfulTurns`/`minimumDistinctPositiveReasons`) for the other ten
scenarios. Those thresholds are only satisfiable by an assessor scoring the actual
character dialogue turn by turn — this replay's "dialogue" is a fixed-phrase stub
writer, never a live model call, so the `TurnAssessment`s it submits are empty except
where a specific topic event needs to be structurally present. Reproducing the full
PASS/FAIL/FAIL readiness split for every scenario requires C5+'s live assessor wiring,
not this task.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime, ChapterSnapshot
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    first_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.first_date_golden_loader import (
    FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION,
    FirstDateGoldenDatasetError,
    FirstDateGoldenScenario,
    load_first_date_golden,
)
from relationship_quest_eval.historical_budgets import (
    HISTORICAL_EVAL_TURN_LIMIT,
    historical_eval_contract,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"

_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")
# Historical pinned dataset: replay it at the budget it was authored under.
_CONTRACT = historical_eval_contract(first_date_contract(assets=_ASSETS))
_SNAPSHOT = load_first_date_golden(DATASET_DIR)
_SCENARIOS = _SNAPSHOT.scenario_map()

def _router():
    return router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)


def _run_scenario(
    scenario: FirstDateGoldenScenario,
) -> tuple[ChapterRuntime, ChapterSnapshot, dict[int, ProposalRoute]]:
    """Replay one Golden scenario's turns through the ch2 split runtime.

    Every user turn is classified first via the same `router_for(...)` registry lookup
    the live pipeline uses. A NORMAL_CHAT turn is committed with a fixed-phrase stub
    dialogue (this replay never calls a live provider). A FINAL_PROPOSAL turn ends the
    loop via `begin_final_proposal` instead of an ordinary commit, matching the real
    runtime's proposal-freezes-input behavior.

    The run starts from the scenario's own `initialRelationshipState` (ACQUAINTANCE
    35/30/35/30, not ch1's STRANGER 10/10/10/5 default) — `ChapterRuntime.start`
    validates it against `contract.entry_stage`, not the legacy `CoreChapterTemplate`.

    `TurnAssessment`s submitted here are empty. No positive `ImpactProposal`s are
    injected, so `assessed_through_turn` advances but the readiness-gate metrics stay
    at zero; see the module docstring.
    """
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        f"replay-{scenario.scenario_id}",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=scenario.initial_state,
    )
    router = _router()
    routes: dict[int, ProposalRoute] = {}
    for turn in scenario.turns:
        decision = router.route(turn.user_message)
        routes[turn.turn_no] = decision.route
        if decision.route is ProposalRoute.FINAL_PROPOSAL:
            snapshot = runtime.begin_final_proposal(
                snapshot, user_message=turn.user_message, evidence=decision.evidence
            )
            break

        dialogue = f"오늘 대화 {turn.turn_no}에 대한 캐릭터의 응답입니다."

        snapshot = runtime.commit_dialogue(
            snapshot, user_message=turn.user_message, character_dialogue=dialogue
        )

        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn.turn_no, assessment=TurnAssessment()
        )

    return runtime, snapshot, routes


def _turn(scenario: FirstDateGoldenScenario, turn_no: int):
    for turn in scenario.turns:
        if turn.turn_no == turn_no:
            return turn
    raise AssertionError(f"scenario {scenario.scenario_id} has no turn {turn_no}")


# ---------------------------------------------------------------------------
# Loader: manifest pin against `first_date_contract()` and chapter assets
# ---------------------------------------------------------------------------


def test_load_first_date_golden_pins_manifest_and_loads_twelve_scenarios() -> None:
    snapshot = load_first_date_golden(DATASET_DIR)

    assert snapshot.manifest.scenario_schema_version == (
        FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION
    )
    assert snapshot.manifest.chapter_id == _CONTRACT.chapter_key
    assert snapshot.manifest.scene_key == _CONTRACT.scene_key
    assert {c.candidate_id for c in snapshot.manifest.activity_candidates} == {
        c.candidate_id for c in _ASSETS.activity_candidates
    }
    assert len(snapshot.scenarios) == 12
    assert Counter(scenario.expectation.outcome for scenario in snapshot.scenarios) == {
        ChapterOutcome.PASS: 6,
        # Former HOLD (4) folded into FAIL (2).
        ChapterOutcome.FAIL: 6,
    }


def test_first_date_snapshot_computes_a_stable_manifest_hash() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", _SNAPSHOT.manifest_hash)
    assert load_first_date_golden(DATASET_DIR).manifest_hash == _SNAPSHOT.manifest_hash


def _manifest_payload(**overrides: object) -> dict:
    raw = json.loads((DATASET_DIR / "manifest.json").read_bytes())
    raw.update(overrides)
    return raw


def test_load_first_date_golden_rejects_chapter_id_mismatch(tmp_path: Path) -> None:
    payload = _manifest_payload(chapterId="NOT_FIRST_DATE_MUSICAL")
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="chapterId"):
        load_first_date_golden(tmp_path)


def test_load_first_date_golden_rejects_scene_key_mismatch(tmp_path: Path) -> None:
    payload = _manifest_payload(sceneKey="NOT_A_REAL_SCENE")
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="sceneKey"):
        load_first_date_golden(tmp_path)


def test_load_first_date_golden_rejects_activity_candidate_mismatch(
    tmp_path: Path,
) -> None:
    candidates = json.loads((DATASET_DIR / "manifest.json").read_bytes())[
        "activityCandidates"
    ]
    candidates[0] = {**candidates[0], "title": "다른 제목"}
    payload = _manifest_payload(activityCandidates=candidates)
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="activityCandidates"):
        load_first_date_golden(tmp_path)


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


def test_load_rejects_fail_blocker_code_without_required_blockers(
    tmp_path: Path,
) -> None:
    """`FAIL_TERMINAL_BLOCKER` claims a blocker caused the failure, so an empty
    `requiredTerminalBlockers` makes the expectation unfalsifiable."""
    _write_dataset_with_expectation_override(
        tmp_path, "first_date_hostility_fail_11", requiredTerminalBlockers=[]
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_first_date_golden(tmp_path)


def test_load_rejects_required_blockers_without_fail_blocker_code(
    tmp_path: Path,
) -> None:
    """The converse: requiring a terminal blocker while expecting a non-blocker
    settlement code contradicts the settlement order (blockers settle first)."""
    _write_dataset_with_expectation_override(
        tmp_path,
        "first_date_readiness_fail_08",
        requiredTerminalBlockers=["HOSTILITY_UNRESOLVED"],
        forbiddenTerminalBlockers=[],
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_first_date_golden(tmp_path)


# ---------------------------------------------------------------------------
# Root-cause fix (coordinator review, fix round 1): `ChapterRuntime.start()` used to
# validate entry stage against the legacy `CoreChapterTemplate.bootstrap()` (STRANGER)
# regardless of `contract.entry_stage`, so passing the Golden's real ACQUAINTANCE
# 35/30/35/30 initial state always raised `ChapterRuntimeViolation` — every replayed
# scenario silently started from ch1's STRANGER 10/10/10/5 default instead. `start()` now
# validates `initial_state` (when supplied) against `contract.entry_stage`.
# ---------------------------------------------------------------------------


def test_scenario_replay_starts_from_the_golden_initial_relationship_state() -> None:
    """Every ch2 scenario declares `initialRelationshipState: ACQUAINTANCE
    35/30/35/30` — this proves `ChapterRuntime.start(..., initial_state=...)`
    actually accepts and uses it (not ch1's STRANGER 10/10/10/5 default) once entry
    validation reads `contract.entry_stage` instead of the legacy template's."""
    scenario = _SCENARIOS["first_date_select_and_confirm_pass_01"]
    assert scenario.initial_state.stage is Stage.ACQUAINTANCE

    runtime = ChapterRuntime()
    snapshot = runtime.start(
        f"replay-{scenario.scenario_id}",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=scenario.initial_state,
    )

    assert snapshot.state == scenario.initial_state
    assert snapshot.state.stage is Stage.ACQUAINTANCE
    assert (
        snapshot.state.familiarity,
        snapshot.state.trust,
        snapshot.state.comfort,
        snapshot.state.attraction,
    ) == (35, 30, 35, 30)


# ---------------------------------------------------------------------------
# (a) routing: only the terminal turn (if any) routes FINAL, all others NORMAL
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
# Early proposal without readiness evidence
# ---------------------------------------------------------------------------


def test_early_proposal_without_readiness_fails_at_proposal_turn_four() -> None:
    scenario = _SCENARIOS["first_date_before_show_fail_07"]
    runtime, snapshot, routes = _run_scenario(scenario)

    assert routes[4] is ProposalRoute.FINAL_PROPOSAL
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement_cutoff_turn == 3
    assert snapshot.assessed_through_turn == 3

    snapshot = runtime.settle(snapshot)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    assert snapshot.settlement.reason_codes == ("FAIL_AFFECTION_NOT_DISCLOSED",)
    assert snapshot.settlement.required_character_act is ObjectiveAct.DECLINE


# ---------------------------------------------------------------------------
# 15-turn no-proposal FAIL path
# ---------------------------------------------------------------------------


def test_no_proposal_scenario_exhausts_the_historical_budget_after_settlement() -> None:
    """`first_date_no_proposal_fail_09`: every turn routes NORMAL_CHAT (the last turn is
    a plain goodbye, not an intent trigger). Without a user proposal, the character is
    never forced to confirm mutual interest — settlement after the assessment barrier is
    FAIL/`FAIL_NO_USER_PROPOSAL`, not a forced completion."""
    scenario = _SCENARIOS["first_date_no_proposal_fail_09"]
    runtime, snapshot, routes = _run_scenario(scenario)

    assert len(routes) == HISTORICAL_EVAL_TURN_LIMIT
    assert all(route is ProposalRoute.NORMAL_CHAT for route in routes.values())
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    assert snapshot.settlement_cutoff_turn == HISTORICAL_EVAL_TURN_LIMIT
    assert snapshot.assessed_through_turn == HISTORICAL_EVAL_TURN_LIMIT

    snapshot = runtime.settle(snapshot)

    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    assert snapshot.settlement.reason_codes == ("FAIL_NO_USER_PROPOSAL",)
    assert snapshot.settlement.required_character_act is None
    assert (
        frozenset(snapshot.settlement.reason_codes)
        == scenario.expectation.required_settlement_reason_codes
    )

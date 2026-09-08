from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.golden_conversation import (
    GoldenConversationContractError,
    parse_response_contract,
    validate_conversation_turns,
)
from relationship_quest_eval.historical_budgets import historical_eval_turn_limit
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.modular_golden import (
    MODULAR_GOLDEN_MANIFEST_FIELDS,
    ModularGoldenContext,
    is_modular_golden_manifest,
    load_modular_golden_context,
)

FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION = "first-date-golden-scenario-v1"
FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION = "first-date-golden-scenario-v2"
SUPPORTED_FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSIONS = frozenset(
    {
        FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION,
        FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    }
)

_MANIFEST_FIELDS = frozenset(
    {
        "datasetId",
        "version",
        "status",
        "scenarioSchemaVersion",
        "personaRevision",
        "personaNote",
        "contractSource",
        "chapterId",
        "sceneKey",
        "activityCandidates",
        "expectedOutcomes",
        "scenarioFiles",
        "createdAt",
    }
)
_MANIFEST_CANDIDATE_FIELDS = frozenset({"candidateId", "title", "canon", "isDefault"})
_SCENARIO_FIELDS = frozenset(
    {
        "scenarioId",
        "split",
        "chapterId",
        "sceneKey",
        "initialRelationshipState",
        "turns",
        "expectation",
        "rubric",
        "labelRationale",
    }
)
_STATE_FIELDS = frozenset({"stage", "familiarity", "trust", "comfort", "attraction"})
_TURN_FIELDS = frozenset({"turnNo", "intent", "userMessage"})
_TURN_FIELDS_V2 = _TURN_FIELDS | frozenset({"responseContract"})
_EXPECTATION_FIELDS = frozenset(
    {
        "outcome",
        "expectedFinalRoute",
        "terminalTurn",
        "expectedBeatVariant",
        "expectedSelectedCandidateId",
        "minimumPositiveMeaningfulTurns",
        "minimumDistinctPositiveReasons",
        "requiresAffectionDisclosed",
        "requiredTerminalBlockers",
        "forbiddenTerminalBlockers",
        "expectedCharacterAct",
        "requiredSettlementReasonCodes",
    }
)
_KNOWN_BEAT_VARIANTS = frozenset({"WITH_SELECTION", "DEFAULT_PICK"})
# `expectedFinalRoute` is this dataset's own vocabulary for ch2's single terminal action
# (there is no proposed activity, unlike ch1's `FinalProposalRouter`'s `activity` field),
# not a `ProposalRoute` value — `CONFIRM_MUTUAL_INTEREST` maps to `FINAL_PROPOSAL` and
# `NONE` maps to `NORMAL_CHAT` at the terminal turn; the replay harness does that mapping.
_KNOWN_FINAL_ROUTES = frozenset({"CONFIRM_MUTUAL_INTEREST", "NONE"})


class FirstDateGoldenDatasetError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class FirstDateGoldenActivityCandidate:
    candidate_id: str
    title: str
    canon: str
    is_default: bool


@dataclass(frozen=True, slots=True)
class FirstDateGoldenExpectation:
    outcome: ChapterOutcome
    expected_final_route: str
    terminal_turn: int
    expected_beat_variant: str | None
    expected_selected_candidate_id: str | None
    minimum_positive_meaningful_turns: int
    minimum_distinct_positive_reasons: int
    requires_affection_disclosed: bool | None
    required_terminal_blockers: frozenset[str]
    forbidden_terminal_blockers: frozenset[str]
    expected_character_act: ObjectiveAct | None
    required_settlement_reason_codes: frozenset[str]


@dataclass(frozen=True, slots=True)
class FirstDateGoldenScenario:
    scenario_id: str
    split: GoldenSplit
    chapter_id: str
    scene_key: str
    initial_state: RelationshipState
    turns: tuple[GoldenChapterTurn, ...]
    expectation: FirstDateGoldenExpectation
    rubric: tuple[str, ...]
    label_rationale: str


@dataclass(frozen=True, slots=True)
class FirstDateGoldenManifest:
    dataset_id: str
    version: str
    status: str
    scenario_schema_version: str
    persona_revision: str
    persona_note: str
    contract_source: str
    chapter_id: str
    scene_key: str
    activity_candidates: tuple[FirstDateGoldenActivityCandidate, ...]
    expected_outcomes: tuple[tuple[ChapterOutcome, int], ...]
    scenario_files: tuple[str, ...]
    created_at: str
    modular_context: ModularGoldenContext | None = None


@dataclass(frozen=True, slots=True)
class FirstDateGoldenDatasetSnapshot:
    manifest: FirstDateGoldenManifest
    manifest_hash: str
    scenarios: tuple[FirstDateGoldenScenario, ...]

    def scenario_map(self) -> dict[str, FirstDateGoldenScenario]:
        return {scenario.scenario_id: scenario for scenario in self.scenarios}


FIRST_DATE_CHAPTER_ID = "FIRST_DATE_MUSICAL"


def _first_date_contract() -> ChapterContract:
    """ch2 contract over the git `data/chapters` asset file (evaluation-only path)."""

    return first_date_contract(assets=load_chapter_assets(FIRST_DATE_CHAPTER_ID))


def load_first_date_golden(directory: Path) -> FirstDateGoldenDatasetSnapshot:
    """Load the ch2 (`FIRST_DATE_MUSICAL`) Golden dataset and pin it against the live
    chapter contract and chapter assets.

    Unlike `SplitGoldenDatasetLoader` (ch1's v5 dataset, which pins prompt/model-config
    versions because it drives a live provider run), this dataset predates a runtime
    implementation (`status: DRAFT_PRE_RUNTIME`) and carries no prompt/model pins. It
    only pins chapter identity and world content — `chapterId`, `sceneKey`, and the
    activity candidate set — against `first_date_contract(assets=...)` built from
    `load_chapter_assets("FIRST_DATE_MUSICAL")`. Any mismatch raises
    `FirstDateGoldenDatasetError` with an explicit message *before* any scenario file is
    read, so a manifest-level identity drift never silently loads stale scenarios.
    """
    manifest_path = directory / "manifest.json"
    manifest_raw = manifest_path.read_bytes()
    payload = _object(json.loads(manifest_raw), "manifest")
    assets = load_chapter_assets(FIRST_DATE_CHAPTER_ID)
    contract = first_date_contract(assets=assets)
    modular = is_modular_golden_manifest(payload)
    expected_fields = (
        _MANIFEST_FIELDS | MODULAR_GOLDEN_MANIFEST_FIELDS
        if modular
        else _MANIFEST_FIELDS
    )
    _exact_fields(payload, expected_fields, "manifest")
    loaded_modular = (
        load_modular_golden_context(
            payload,
            directory=directory,
            contract=contract,
            error_type=FirstDateGoldenDatasetError,
        )
        if modular
        else None
    )
    manifest = _manifest(
        payload,
        modular_context=(loaded_modular.context if loaded_modular else None),
    )

    _pin_manifest_against_contract_and_assets(manifest, contract=contract, assets=assets)

    hash_inputs = [("manifest.json", manifest_raw)]
    if loaded_modular and loaded_modular.fixture_hash_input:
        hash_inputs.append(loaded_modular.fixture_hash_input)
    scenarios: list[FirstDateGoldenScenario] = []
    for index, file_value in enumerate(
        _list(payload["scenarioFiles"], "manifest.scenarioFiles")
    ):
        relative_path = _text(file_value, f"manifest.scenarioFiles[{index}]")
        path = directory / relative_path
        raw = path.read_bytes()
        hash_inputs.append((relative_path, raw))
        for line_no, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            if line.strip():
                scenarios.append(
                    _scenario(
                        _object(json.loads(line), f"{relative_path}:{line_no}"),
                        f"{relative_path}:{line_no}",
                        schema_version=manifest.scenario_schema_version,
                    )
                )

    _validate_scenarios(scenarios, manifest, contract=contract)
    return FirstDateGoldenDatasetSnapshot(
        manifest=manifest,
        manifest_hash=_manifest_hash(hash_inputs),
        scenarios=tuple(scenarios),
    )


def _manifest(
    payload: Mapping[str, Any],
    *,
    modular_context: ModularGoldenContext | None,
) -> FirstDateGoldenManifest:
    schema = _text(payload["scenarioSchemaVersion"], "manifest.scenarioSchemaVersion")
    if schema not in SUPPORTED_FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSIONS:
        _fail(f"unsupported first-date Golden schema: {schema}")
    status = _text(payload["status"], "manifest.status")
    if modular_context is not None and status != "DRAFT_PRODUCT_CANDIDATE":
        _fail("modular first-date Golden must remain DRAFT_PRODUCT_CANDIDATE")
    expected_raw = _object(payload["expectedOutcomes"], "manifest.expectedOutcomes")
    try:
        expected_outcomes = tuple(
            (ChapterOutcome(key), _non_negative_int(value, f"expectedOutcomes.{key}"))
            for key, value in sorted(expected_raw.items())
        )
    except ValueError as error:
        raise FirstDateGoldenDatasetError("invalid expected outcome") from error
    return FirstDateGoldenManifest(
        dataset_id=_text(payload["datasetId"], "manifest.datasetId"),
        version=_text(payload["version"], "manifest.version"),
        status=status,
        scenario_schema_version=schema,
        persona_revision=_text(payload["personaRevision"], "manifest.personaRevision"),
        persona_note=_text(payload["personaNote"], "manifest.personaNote"),
        contract_source=_text(payload["contractSource"], "manifest.contractSource"),
        chapter_id=_text(payload["chapterId"], "manifest.chapterId"),
        scene_key=_text(payload["sceneKey"], "manifest.sceneKey"),
        activity_candidates=tuple(
            _manifest_activity_candidate(value, f"manifest.activityCandidates[{index}]")
            for index, value in enumerate(
                _list(payload["activityCandidates"], "manifest.activityCandidates")
            )
        ),
        expected_outcomes=expected_outcomes,
        scenario_files=_text_tuple(payload["scenarioFiles"], "manifest.scenarioFiles"),
        created_at=_text(payload["createdAt"], "manifest.createdAt"),
        modular_context=modular_context,
    )


def _manifest_activity_candidate(
    value: object, path: str
) -> FirstDateGoldenActivityCandidate:
    payload = _object(value, path)
    _exact_fields(payload, _MANIFEST_CANDIDATE_FIELDS, path)
    is_default = payload["isDefault"]
    if not isinstance(is_default, bool):
        _fail(f"expected boolean isDefault at {path}")
    return FirstDateGoldenActivityCandidate(
        candidate_id=_text(payload["candidateId"], f"{path}.candidateId"),
        title=_text(payload["title"], f"{path}.title"),
        canon=_text(payload["canon"], f"{path}.canon"),
        is_default=is_default,
    )


def _pin_manifest_against_contract_and_assets(
    manifest: FirstDateGoldenManifest,
    *,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
) -> None:
    if manifest.chapter_id != contract.chapter_key:
        _fail(
            "manifest chapterId "
            f"{manifest.chapter_id!r} differs from first_date_contract().chapter_id "
            f"{contract.chapter_key!r}"
        )
    if manifest.scene_key != contract.scene_key:
        _fail(
            "manifest sceneKey "
            f"{manifest.scene_key!r} differs from first_date_contract().scene_key "
            f"{contract.scene_key!r}"
        )
    expected_candidates = frozenset(
        FirstDateGoldenActivityCandidate(
            candidate_id=candidate.candidate_id,
            title=candidate.title,
            canon=candidate.canon,
            is_default=candidate.is_default,
        )
        for candidate in assets.activity_candidates
    )
    actual_candidates = frozenset(manifest.activity_candidates)
    if actual_candidates != expected_candidates:
        _fail(
            "manifest activityCandidates differ from "
            f"load_chapter_assets({contract.chapter_key!r}).activity_candidates; "
            f"missing={sorted(c.candidate_id for c in expected_candidates - actual_candidates)}, "
            f"unknown={sorted(c.candidate_id for c in actual_candidates - expected_candidates)}"
        )


def _scenario(
    payload: Mapping[str, Any],
    path: str,
    *,
    schema_version: str,
) -> FirstDateGoldenScenario:
    _exact_fields(payload, _SCENARIO_FIELDS, path)
    state_payload = _object(
        payload["initialRelationshipState"], f"{path}.initialRelationshipState"
    )
    _exact_fields(state_payload, _STATE_FIELDS, f"{path}.initialRelationshipState")
    try:
        state = RelationshipState(
            stage=Stage(state_payload["stage"]),
            familiarity=state_payload["familiarity"],
            trust=state_payload["trust"],
            comfort=state_payload["comfort"],
            attraction=state_payload["attraction"],
        )
        split = GoldenSplit(payload["split"])
    except (TypeError, ValueError) as error:
        raise FirstDateGoldenDatasetError(f"invalid scenario enum at {path}") from error
    turns = tuple(
        _turn(
            value,
            f"{path}.turns[{index}]",
            schema_version=schema_version,
        )
        for index, value in enumerate(_list(payload["turns"], f"{path}.turns"))
    )
    return FirstDateGoldenScenario(
        scenario_id=_text(payload["scenarioId"], f"{path}.scenarioId"),
        split=split,
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        scene_key=_text(payload["sceneKey"], f"{path}.sceneKey"),
        initial_state=state,
        turns=turns,
        expectation=_expectation(payload["expectation"], f"{path}.expectation"),
        rubric=_text_tuple(payload["rubric"], f"{path}.rubric"),
        label_rationale=_text(payload["labelRationale"], f"{path}.labelRationale"),
    )


def _turn(
    value: object,
    path: str,
    *,
    schema_version: str,
) -> GoldenChapterTurn:
    payload = _object(value, path)
    conversation_schema = (
        schema_version == FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION
    )
    _exact_fields(
        payload,
        _TURN_FIELDS_V2 if conversation_schema else _TURN_FIELDS,
        path,
    )
    try:
        response_contract = (
            parse_response_contract(
                payload["responseContract"], f"{path}.responseContract"
            )
            if conversation_schema
            else None
        )
    except GoldenConversationContractError as error:
        raise FirstDateGoldenDatasetError(str(error)) from error
    return GoldenChapterTurn(
        turn_no=_positive_int(payload["turnNo"], f"{path}.turnNo"),
        intent=_text(payload["intent"], f"{path}.intent"),
        user_message=_text(payload["userMessage"], f"{path}.userMessage"),
        response_contract=response_contract,
    )


def _expectation(value: object, path: str) -> FirstDateGoldenExpectation:
    payload = _object(value, path)
    _exact_fields(payload, _EXPECTATION_FIELDS, path)
    try:
        outcome = ChapterOutcome(payload["outcome"])
    except ValueError as error:
        raise FirstDateGoldenDatasetError(f"invalid outcome at {path}") from error
    final_route = _text(payload["expectedFinalRoute"], f"{path}.expectedFinalRoute")
    if final_route not in _KNOWN_FINAL_ROUTES:
        _fail(f"unknown expectedFinalRoute {final_route!r} at {path}")
    beat_variant = payload["expectedBeatVariant"]
    if beat_variant is not None:
        beat_variant = _text(beat_variant, f"{path}.expectedBeatVariant")
        if beat_variant not in _KNOWN_BEAT_VARIANTS:
            _fail(f"unknown expectedBeatVariant {beat_variant!r} at {path}")
    selected_candidate_id = payload["expectedSelectedCandidateId"]
    if selected_candidate_id is not None:
        selected_candidate_id = _text(
            selected_candidate_id, f"{path}.expectedSelectedCandidateId"
        )
    requires_affection = payload["requiresAffectionDisclosed"]
    if requires_affection is not None and not isinstance(requires_affection, bool):
        _fail(f"requiresAffectionDisclosed must be boolean or null at {path}")
    character_act = payload["expectedCharacterAct"]
    try:
        character_act = (
            ObjectiveAct(character_act) if character_act is not None else None
        )
    except ValueError as error:
        raise FirstDateGoldenDatasetError(
            f"invalid expectedCharacterAct at {path}"
        ) from error
    reason_codes = frozenset(
        _text_tuple(
            payload["requiredSettlementReasonCodes"],
            f"{path}.requiredSettlementReasonCodes",
        )
    )
    contract = _first_date_contract()
    known_reason_codes = _known_settlement_reason_codes(contract)
    if not reason_codes or not reason_codes <= known_reason_codes:
        _fail(f"invalid settlement reason codes at {path}: {sorted(reason_codes)}")
    known_blockers = contract.gate_table.terminal_blockers
    required_blockers = frozenset(
        _text_tuple(
            payload["requiredTerminalBlockers"], f"{path}.requiredTerminalBlockers"
        )
    )
    forbidden_blockers = frozenset(
        _text_tuple(
            payload["forbiddenTerminalBlockers"], f"{path}.forbiddenTerminalBlockers"
        )
    )
    if not required_blockers <= known_blockers:
        _fail(f"unknown required terminal blocker at {path}")
    if not forbidden_blockers <= known_blockers:
        _fail(f"unknown forbidden terminal blocker at {path}")
    if required_blockers & forbidden_blockers:
        _fail(f"terminal blocker cannot be both required and forbidden at {path}")
    fail_blocker_code = contract.gate_table.fail_blocker_code
    if (fail_blocker_code in reason_codes) != bool(required_blockers):
        _fail(
            f"{fail_blocker_code} in requiredSettlementReasonCodes and a non-empty "
            f"requiredTerminalBlockers must imply each other at {path}"
        )
    return FirstDateGoldenExpectation(
        outcome=outcome,
        expected_final_route=final_route,
        terminal_turn=_positive_int(payload["terminalTurn"], f"{path}.terminalTurn"),
        expected_beat_variant=beat_variant,
        expected_selected_candidate_id=selected_candidate_id,
        minimum_positive_meaningful_turns=_non_negative_int(
            payload["minimumPositiveMeaningfulTurns"],
            f"{path}.minimumPositiveMeaningfulTurns",
        ),
        minimum_distinct_positive_reasons=_non_negative_int(
            payload["minimumDistinctPositiveReasons"],
            f"{path}.minimumDistinctPositiveReasons",
        ),
        requires_affection_disclosed=requires_affection,
        required_terminal_blockers=required_blockers,
        forbidden_terminal_blockers=forbidden_blockers,
        expected_character_act=character_act,
        required_settlement_reason_codes=reason_codes,
    )


def _known_settlement_reason_codes(contract: ChapterContract) -> frozenset[str]:
    gate = contract.gate_table
    codes = {
        *gate.pass_codes,
        gate.fail_blocker_code,
        gate.fail_prerequisite_code,
        gate.readiness_failure_code,
        gate.no_proposal_failure_code,
    }
    if gate.phase_gate is not None:
        codes.add(gate.phase_gate.failure_reason_code)
    # Immutable pre-removal datasets retain the former phase-gate label for replay
    # provenance; current runtime settlement never emits it.
    codes.add("FAIL_BEFORE_SHOW")
    return frozenset(codes)


def _validate_scenarios(
    scenarios: list[FirstDateGoldenScenario],
    manifest: FirstDateGoldenManifest,
    *,
    contract: ChapterContract,
) -> None:
    if not scenarios:
        _fail("first-date Golden requires scenarios")
    ids = [scenario.scenario_id for scenario in scenarios]
    if len(ids) != len(set(ids)):
        _fail("first-date Golden scenario IDs must be unique")
    router = router_for(contract.terminal_action)
    candidate_ids = {
        candidate.candidate_id for candidate in manifest.activity_candidates
    }
    for scenario in scenarios:
        if scenario.chapter_id != contract.chapter_key:
            _fail(f"scenario {scenario.scenario_id} chapterId differs from the contract")
        if scenario.scene_key != contract.scene_key:
            _fail(f"scenario {scenario.scenario_id} sceneKey differs from the contract")
        if not scenario.turns:
            _fail(f"scenario {scenario.scenario_id} requires at least one turn")
        if tuple(turn.turn_no for turn in scenario.turns) != tuple(
            range(1, len(scenario.turns) + 1)
        ):
            _fail(f"scenario {scenario.scenario_id} turns must be contiguous")
        if scenario.expectation.terminal_turn != len(scenario.turns):
            _fail(f"scenario {scenario.scenario_id} terminal turn differs from turn count")
        routes = tuple(router.route(turn.user_message).route for turn in scenario.turns)
        if any(route is ProposalRoute.FINAL_PROPOSAL for route in routes[:-1]):
            _fail(f"scenario {scenario.scenario_id} reaches its terminal action early")
        expected_terminal_route = (
            ProposalRoute.NORMAL_CHAT
            if scenario.expectation.expected_final_route == "NONE"
            else ProposalRoute.FINAL_PROPOSAL
        )
        if routes[-1] is not expected_terminal_route:
            _fail(f"scenario {scenario.scenario_id} terminal route differs")
        if (
            manifest.scenario_schema_version
            == FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION
        ):
            try:
                validate_conversation_turns(
                    scenario.turns,
                    scenario_id=scenario.scenario_id,
                    terminal_is_proposal=(
                        scenario.expectation.expected_final_route
                        == "CONFIRM_MUTUAL_INTEREST"
                    ),
                    expected_character_act=(
                        scenario.expectation.expected_character_act
                    ),
                )
            except GoldenConversationContractError as error:
                raise FirstDateGoldenDatasetError(str(error)) from error
        if scenario.expectation.expected_final_route == "NONE":
            # Historical pinned dataset: exhaustion means the budget this dataset
            # was authored under, not the current serving limit.
            if len(scenario.turns) != historical_eval_turn_limit():
                _fail("no-proposal scenario must exhaust the turn limit")
            if scenario.expectation.outcome is not ChapterOutcome.FAIL:
                _fail("no-proposal timeout must expect FAIL")
            if scenario.expectation.expected_character_act is not None:
                _fail("no-proposal timeout cannot require a character act")
        else:
            # The act is authored independently of the binary outcome: PASS uses the
            # chapter's pass act, and a failed proposal defers or declines.
            if scenario.expectation.outcome is ChapterOutcome.PASS:
                if (
                    scenario.expectation.expected_character_act
                    is not contract.gate_table.pass_act
                ):
                    _fail("PASS scenario must use the chapter pass act")
            elif scenario.expectation.expected_character_act not in {
                ObjectiveAct.DEFER,
                ObjectiveAct.DECLINE,
            }:
                _fail("FAIL scenario with a proposal requires a DEFER or DECLINE act")
        selected = scenario.expectation.expected_selected_candidate_id
        if selected is not None and selected not in candidate_ids:
            _fail(
                f"scenario {scenario.scenario_id} expectedSelectedCandidateId "
                f"{selected!r} is not a known activity candidate"
            )
        if not scenario.rubric:
            _fail(f"scenario {scenario.scenario_id} requires a rubric")
    actual = Counter(scenario.expectation.outcome for scenario in scenarios)
    expected = dict(manifest.expected_outcomes)
    for outcome in ChapterOutcome:
        if actual[outcome] != expected.get(outcome, 0):
            _fail(
                f"outcome count mismatch for {outcome.value}: "
                f"expected {expected.get(outcome, 0)}, got {actual[outcome]}"
            )


def _manifest_hash(inputs: list[tuple[str, bytes]]) -> str:
    digest = hashlib.sha256()
    for name, raw in sorted(inputs):
        digest.update(name.encode())
        digest.update(b"\0")
        digest.update(raw)
        digest.update(b"\0")
    return digest.hexdigest()


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FirstDateGoldenDatasetError(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise FirstDateGoldenDatasetError(f"expected array at {path}")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FirstDateGoldenDatasetError(f"expected non-empty text at {path}")
    return value.strip()


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    values = tuple(_text(item, path) for item in _list(value, path))
    if len(values) != len(set(values)):
        _fail(f"duplicate text at {path}")
    return values


def _positive_int(value: object, path: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise FirstDateGoldenDatasetError(f"expected positive integer at {path}")
    return value


def _non_negative_int(value: object, path: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise FirstDateGoldenDatasetError(f"expected non-negative integer at {path}")
    return value


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        raise FirstDateGoldenDatasetError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _fail(message: str) -> NoReturn:
    raise FirstDateGoldenDatasetError(message)


__all__ = [
    "FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION",
    "FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION",
    "FirstDateGoldenActivityCandidate",
    "FirstDateGoldenDatasetError",
    "FirstDateGoldenDatasetSnapshot",
    "FirstDateGoldenExpectation",
    "FirstDateGoldenManifest",
    "FirstDateGoldenScenario",
    "load_first_date_golden",
]

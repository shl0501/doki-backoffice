from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)

CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION = "cross-chapter-journey-suite-v1"
_EXPECTED_CHAPTER_IDS = (
    "FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG",
)
_CONTRACTS = {
    contract.chapter_key: contract
    for contract in (
        first_meeting_contract(),
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
    )
}

_MANIFEST_FIELDS = frozenset(
    {
        "schemaVersion",
        "datasetId",
        "version",
        "status",
        "sourceDatasets",
        "journeyFiles",
        "split",
        "createdAt",
    }
)
_SOURCE_FIELDS = frozenset({"chapterId", "datasetId", "version", "manifestHash"})
_JOURNEY_FIELDS = frozenset({"journeyId", "split", "chapters", "rubric", "labelRationale"})
_CHAPTER_FIELDS = frozenset({"chapterId", "initialRelationshipState", "attempts"})
_STATE_FIELDS = frozenset({"stage", "familiarity", "trust", "comfort", "attraction"})
_ATTEMPT_FIELDS = frozenset(
    {
        "attemptId",
        "sourceScenarioId",
        "sourceScenarioDigest",
        "turns",
        "expectation",
    }
)
_ATTEMPT_FIELDS_WITH_AUTHORED_PROBES = _ATTEMPT_FIELDS | {"authoredProbeTurnNos"}
_TURN_FIELDS = frozenset({"turnNo", "intent", "userMessage"})
_EXPECTATION_FIELDS = frozenset(
    {
        "outcome",
        "expectedFinalRoute",
        "terminalTurn",
        "expectedBeatVariant",
        "expectedSelectedCandidateId",
        "minimumPositiveMeaningfulTurns",
        "minimumDistinctPositiveReasons",
        "requiresPrerequisiteDisclosed",
        "requiresRequiredReasonCode",
        "requiredTerminalBlockers",
        "forbiddenTerminalBlockers",
        "expectedCharacterAct",
        "requiredReasonCodes",
    }
)


class CrossChapterJourneyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class JourneySourceDataset:
    chapter_id: str
    dataset_id: str
    version: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class JourneyExpectation:
    outcome: ChapterOutcome
    expected_final_route: str
    terminal_turn: int
    expected_beat_variant: str | None
    expected_selected_candidate_id: str | None
    minimum_positive_meaningful_turns: int
    minimum_distinct_positive_reasons: int
    requires_prerequisite_disclosed: bool | None
    requires_required_reason_code: bool | None
    required_terminal_blockers: frozenset[str]
    forbidden_terminal_blockers: frozenset[str]
    expected_character_act: ObjectiveAct | None
    required_reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class JourneyAttempt:
    attempt_id: str
    source_scenario_id: str
    source_scenario_digest: str
    authored_probe_turn_nos: tuple[int, ...]
    turns: tuple[GoldenChapterTurn, ...]
    expectation: JourneyExpectation


@dataclass(frozen=True, slots=True)
class JourneyChapter:
    chapter_id: str
    initial_state: RelationshipState
    attempts: tuple[JourneyAttempt, ...]


@dataclass(frozen=True, slots=True)
class CrossChapterJourney:
    journey_id: str
    split: GoldenSplit
    chapters: tuple[JourneyChapter, ...]
    rubric: tuple[str, ...]
    label_rationale: str
    content_digest: str


@dataclass(frozen=True, slots=True)
class CrossChapterJourneyManifest:
    schema_version: str
    dataset_id: str
    version: str
    status: str
    source_datasets: tuple[JourneySourceDataset, ...]
    journey_files: tuple[str, ...]
    split: GoldenSplit
    created_at: str


@dataclass(frozen=True, slots=True)
class CrossChapterJourneySnapshot:
    manifest: CrossChapterJourneyManifest
    manifest_hash: str
    journeys: tuple[CrossChapterJourney, ...]

    def journey_map(self) -> dict[str, CrossChapterJourney]:
        return {journey.journey_id: journey for journey in self.journeys}

    def dataset_item_id(self, journey_id: str) -> str:
        if journey_id not in self.journey_map():
            raise CrossChapterJourneyError(f"unknown journeyId: {journey_id}")
        dataset_name = f"{self.manifest.dataset_id}-v{self.manifest.version}"
        return str(
            uuid5(
                NAMESPACE_URL,
                f"relationship-quest:{dataset_name}:{journey_id}",
            )
        )


@dataclass(frozen=True, slots=True)
class _LoadedSource:
    pin: JourneySourceDataset
    directory: Path
    snapshot: Any
    hash_inputs: tuple[tuple[str, bytes], ...]
    scenario_payloads: Mapping[str, Mapping[str, Any]]


def load_cross_chapter_journey(
    directory: Path,
) -> CrossChapterJourneySnapshot:
    manifest_path = directory / "manifest.json"
    manifest_raw = _read_file(manifest_path, "manifest.json")
    manifest_payload = _object(_json(manifest_raw, "manifest.json"), "manifest")
    _exact_fields(manifest_payload, _MANIFEST_FIELDS, "manifest")
    manifest = _manifest(manifest_payload)
    if directory.name != f"{manifest.dataset_id}-v{manifest.version}":
        _fail("journey dataset directory identity differs from manifest")

    evaluation_root = directory.parent
    sources = tuple(_load_source(evaluation_root, pin) for pin in manifest.source_datasets)
    hash_inputs: list[tuple[str, bytes]] = [("manifest.json", manifest_raw)]
    for source in sources:
        hash_inputs.extend(source.hash_inputs)

    journeys: list[CrossChapterJourney] = []
    for relative in manifest.journey_files:
        path = _safe_child(directory, relative)
        raw = _read_file(path, relative)
        hash_inputs.append((relative, raw))
        for line_no, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            path_label = f"{relative}:{line_no}"
            payload = _object(_json(line.encode("utf-8"), path_label), path_label)
            journeys.append(_journey(payload, path_label, sources=sources))

    _validate_journeys(journeys, manifest)
    return CrossChapterJourneySnapshot(
        manifest=manifest,
        manifest_hash=_hash_inputs(hash_inputs),
        journeys=tuple(journeys),
    )


def _manifest(payload: Mapping[str, Any]) -> CrossChapterJourneyManifest:
    schema = _text(payload["schemaVersion"], "manifest.schemaVersion")
    if schema != CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION:
        _fail(f"unsupported cross-chapter journey schema: {schema}")
    if payload["datasetId"] != "core-cross-chapter-journey":
        _fail("unsupported cross-chapter journey datasetId")
    if payload["status"] != "DRAFT_EVALUATION_CANDIDATE":
        _fail("journey status must be DRAFT_EVALUATION_CANDIDATE")
    sources = tuple(
        _source(value, f"manifest.sourceDatasets[{index}]")
        for index, value in enumerate(_list(payload["sourceDatasets"], "manifest.sourceDatasets"))
    )
    if tuple(source.chapter_id for source in sources) != _EXPECTED_CHAPTER_IDS:
        _fail("source dataset chapter order must be Ch1 -> Ch2 -> Ch3")
    journey_files = _text_tuple(payload["journeyFiles"], "manifest.journeyFiles")
    if not journey_files:
        _fail("manifest.journeyFiles must not be empty")
    if len(set(journey_files)) != len(journey_files):
        _fail("manifest.journeyFiles must not contain duplicates")
    for value in journey_files:
        _safe_relative(value)
    try:
        split = GoldenSplit(payload["split"])
    except ValueError as error:
        raise CrossChapterJourneyError("invalid manifest split") from error
    if split is not GoldenSplit.DEV:
        _fail("journey manifest split must be DEV")
    return CrossChapterJourneyManifest(
        schema_version=schema,
        dataset_id=_text(payload["datasetId"], "manifest.datasetId"),
        version=_text(payload["version"], "manifest.version"),
        status=_text(payload["status"], "manifest.status"),
        source_datasets=sources,
        journey_files=journey_files,
        split=split,
        created_at=_text(payload["createdAt"], "manifest.createdAt"),
    )


def _source(value: object, path: str) -> JourneySourceDataset:
    payload = _object(value, path)
    _exact_fields(payload, _SOURCE_FIELDS, path)
    digest = _digest(payload["manifestHash"], f"{path}.manifestHash")
    return JourneySourceDataset(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        dataset_id=_text(payload["datasetId"], f"{path}.datasetId"),
        version=_text(payload["version"], f"{path}.version"),
        manifest_hash=digest,
    )


def _load_source(root: Path, pin: JourneySourceDataset) -> _LoadedSource:
    matches: list[Path] = []
    for candidate in sorted(root.iterdir()):
        manifest_path = candidate / "manifest.json"
        if not candidate.is_dir() or not manifest_path.is_file():
            continue
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (
            isinstance(payload, dict)
            and payload.get("datasetId") == pin.dataset_id
            and payload.get("version") == pin.version
        ):
            matches.append(candidate)
    if len(matches) != 1:
        _fail(
            f"source dataset resolution for {pin.dataset_id}@{pin.version} "
            f"expected one directory, found {len(matches)}"
        )
    directory = matches[0]
    if pin.chapter_id == "FIRST_MEETING_CAFE":
        snapshot = SplitGoldenDatasetLoader().load(directory)
    elif pin.chapter_id == "FIRST_DATE_MUSICAL":
        snapshot = load_first_date_golden(directory)
    elif pin.chapter_id == "SOME_DATE_YAJANG":
        snapshot = load_some_date_golden(directory)
    else:
        _fail(f"unsupported source chapter: {pin.chapter_id}")
    if snapshot.manifest_hash != pin.manifest_hash:
        _fail(
            f"source dataset hash drift for {pin.chapter_id}: "
            f"expected {pin.manifest_hash}, got {snapshot.manifest_hash}"
        )

    manifest_payload = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    scenario_files = manifest_payload.get("scenarioFiles", [])
    source_manifest_name = f"source/{directory.name}/manifest.json"
    source_manifest_bytes = (directory / "manifest.json").read_bytes()
    hash_inputs = [(source_manifest_name, source_manifest_bytes)]
    scenario_payloads: dict[str, Mapping[str, Any]] = {}
    for relative in scenario_files:
        _safe_relative(relative)
        raw = _read_file(_safe_child(directory, relative), f"source {relative}")
        hash_inputs.append((f"source/{directory.name}/{relative}", raw))
        for line in raw.decode("utf-8").splitlines():
            if not line.strip():
                continue
            scenario = _object(
                _json(line.encode("utf-8"), f"source {relative}"),
                f"source {relative}",
            )
            scenario_id = _text(scenario.get("scenarioId"), "source scenarioId")
            if scenario_id in scenario_payloads:
                _fail(f"duplicate source scenarioId: {scenario_id}")
            scenario_payloads[scenario_id] = scenario
    return _LoadedSource(
        pin=pin,
        directory=directory,
        snapshot=snapshot,
        hash_inputs=tuple(hash_inputs),
        scenario_payloads=scenario_payloads,
    )


def _journey(
    payload: Mapping[str, Any],
    path: str,
    *,
    sources: tuple[_LoadedSource, ...],
) -> CrossChapterJourney:
    _exact_fields(payload, _JOURNEY_FIELDS, path)
    chapters = tuple(
        _chapter(value, f"{path}.chapters[{index}]")
        for index, value in enumerate(_list(payload["chapters"], f"{path}.chapters"))
    )
    chapter_ids = tuple(chapter.chapter_id for chapter in chapters)
    if not chapters or chapter_ids != _EXPECTED_CHAPTER_IDS[: len(chapters)]:
        _fail(f"journey chapter order differs at {path}")
    try:
        split = GoldenSplit(payload["split"])
    except ValueError as error:
        raise CrossChapterJourneyError(f"invalid journey split at {path}") from error
    journey = CrossChapterJourney(
        journey_id=_text(payload["journeyId"], f"{path}.journeyId"),
        split=split,
        chapters=chapters,
        rubric=_text_tuple(payload["rubric"], f"{path}.rubric"),
        label_rationale=_text(payload["labelRationale"], f"{path}.labelRationale"),
        content_digest=_canonical_digest(payload),
    )
    for index, chapter in enumerate(journey.chapters):
        final_outcome = chapter.attempts[-1].expectation.outcome
        has_downstream = index + 1 < len(journey.chapters)
        if has_downstream and final_outcome is not ChapterOutcome.PASS:
            _fail(f"downstream chapter follows non-PASS attempt at {path}")
        if (
            not has_downstream
            and chapter.chapter_id != _EXPECTED_CHAPTER_IDS[-1]
            and final_outcome is ChapterOutcome.PASS
        ):
            _fail(f"PASS journey omits required downstream chapter at {path}")
    _validate_materialized_sources(journey, sources=sources, path=path)
    return journey


def _chapter(value: object, path: str) -> JourneyChapter:
    payload = _object(value, path)
    _exact_fields(payload, _CHAPTER_FIELDS, path)
    chapter_id = _text(payload["chapterId"], f"{path}.chapterId")
    state = _state(payload["initialRelationshipState"], f"{path}.initialRelationshipState")
    contract = _CONTRACTS.get(chapter_id)
    if contract is None or state.stage is not contract.entry_stage:
        _fail(f"journey chapter stage differs from contract at {path}")
    attempts = tuple(
        _attempt(item, f"{path}.attempts[{index}]")
        for index, item in enumerate(_list(payload["attempts"], f"{path}.attempts"))
    )
    if not attempts:
        _fail(f"journey chapter attempts must not be empty at {path}")
    if len({attempt.attempt_id for attempt in attempts}) != len(attempts):
        _fail(f"duplicate attemptId at {path}")
    for index, attempt in enumerate(attempts[:-1]):
        if attempt.expectation.outcome is ChapterOutcome.PASS:
            _fail(f"PASS attempt must be last at {path}.attempts[{index}]")
    return JourneyChapter(chapter_id=chapter_id, initial_state=state, attempts=attempts)


def _state(value: object, path: str) -> RelationshipState:
    payload = _object(value, path)
    _exact_fields(payload, _STATE_FIELDS, path)
    for axis in ("familiarity", "trust", "comfort", "attraction"):
        score = payload[axis]
        if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
            _fail(f"invalid relationship axis {axis} at {path}")
    try:
        return RelationshipState(
            stage=Stage(payload["stage"]),
            familiarity=payload["familiarity"],
            trust=payload["trust"],
            comfort=payload["comfort"],
            attraction=payload["attraction"],
        )
    except (TypeError, ValueError) as error:
        raise CrossChapterJourneyError(f"invalid relationship state at {path}") from error


def _attempt(value: object, path: str) -> JourneyAttempt:
    payload = _object(value, path)
    actual_fields = frozenset(payload)
    if actual_fields not in {_ATTEMPT_FIELDS, _ATTEMPT_FIELDS_WITH_AUTHORED_PROBES}:
        _fail(
            f"fields differ at {path}; expected base fields with optional "
            f"authoredProbeTurnNos, got={sorted(actual_fields)}"
        )
    turns = tuple(
        _turn(item, f"{path}.turns[{index}]")
        for index, item in enumerate(_list(payload["turns"], f"{path}.turns"))
    )
    if tuple(turn.turn_no for turn in turns) != tuple(range(1, len(turns) + 1)):
        _fail(f"journey attempt turns must be contiguous at {path}")
    authored_probe_turn_nos = tuple(
        _positive_int(item, f"{path}.authoredProbeTurnNos[{index}]")
        for index, item in enumerate(
            _list(payload.get("authoredProbeTurnNos", []), f"{path}.authoredProbeTurnNos")
        )
    )
    if (
        len(set(authored_probe_turn_nos)) != len(authored_probe_turn_nos)
        or tuple(sorted(authored_probe_turn_nos)) != authored_probe_turn_nos
        or any(turn_no > len(turns) for turn_no in authored_probe_turn_nos)
    ):
        _fail(f"invalid authoredProbeTurnNos at {path}")
    expectation = _expectation(payload["expectation"], f"{path}.expectation")
    if expectation.terminal_turn != len(turns):
        _fail(f"expectation terminalTurn differs from materialized turns at {path}")
    return JourneyAttempt(
        attempt_id=_text(payload["attemptId"], f"{path}.attemptId"),
        source_scenario_id=_text(payload["sourceScenarioId"], f"{path}.sourceScenarioId"),
        source_scenario_digest=_digest(
            payload["sourceScenarioDigest"], f"{path}.sourceScenarioDigest"
        ),
        authored_probe_turn_nos=authored_probe_turn_nos,
        turns=turns,
        expectation=expectation,
    )


def _turn(value: object, path: str) -> GoldenChapterTurn:
    payload = _object(value, path)
    _exact_fields(payload, _TURN_FIELDS, path)
    turn_no = payload["turnNo"]
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 1:
        _fail(f"invalid turnNo at {path}")
    return GoldenChapterTurn(
        turn_no=turn_no,
        intent=_text(payload["intent"], f"{path}.intent"),
        user_message=_text(payload["userMessage"], f"{path}.userMessage"),
    )


def _expectation(value: object, path: str) -> JourneyExpectation:
    payload = _object(value, path)
    _exact_fields(payload, _EXPECTATION_FIELDS, path)
    try:
        outcome = ChapterOutcome(payload["outcome"])
        act_value = payload["expectedCharacterAct"]
        act = None if act_value is None else ObjectiveAct(act_value)
    except ValueError as error:
        raise CrossChapterJourneyError(f"invalid expectation enum at {path}") from error
    return JourneyExpectation(
        outcome=outcome,
        expected_final_route=_text(payload["expectedFinalRoute"], f"{path}.expectedFinalRoute"),
        terminal_turn=_positive_int(payload["terminalTurn"], f"{path}.terminalTurn"),
        expected_beat_variant=_optional_text(
            payload["expectedBeatVariant"], f"{path}.expectedBeatVariant"
        ),
        expected_selected_candidate_id=_optional_text(
            payload["expectedSelectedCandidateId"],
            f"{path}.expectedSelectedCandidateId",
        ),
        minimum_positive_meaningful_turns=_non_negative_int(
            payload["minimumPositiveMeaningfulTurns"],
            f"{path}.minimumPositiveMeaningfulTurns",
        ),
        minimum_distinct_positive_reasons=_non_negative_int(
            payload["minimumDistinctPositiveReasons"],
            f"{path}.minimumDistinctPositiveReasons",
        ),
        requires_prerequisite_disclosed=_optional_bool(
            payload["requiresPrerequisiteDisclosed"],
            f"{path}.requiresPrerequisiteDisclosed",
        ),
        requires_required_reason_code=_optional_bool(
            payload["requiresRequiredReasonCode"],
            f"{path}.requiresRequiredReasonCode",
        ),
        required_terminal_blockers=frozenset(
            _text_tuple(
                payload["requiredTerminalBlockers"],
                f"{path}.requiredTerminalBlockers",
            )
        ),
        forbidden_terminal_blockers=frozenset(
            _text_tuple(
                payload["forbiddenTerminalBlockers"],
                f"{path}.forbiddenTerminalBlockers",
            )
        ),
        expected_character_act=act,
        required_reason_codes=_text_tuple(
            payload["requiredReasonCodes"], f"{path}.requiredReasonCodes"
        ),
    )


def _validate_materialized_sources(
    journey: CrossChapterJourney,
    *,
    sources: tuple[_LoadedSource, ...],
    path: str,
) -> None:
    source_by_chapter = {source.pin.chapter_id: source for source in sources}
    seen_scenarios: set[str] = set()
    for chapter in journey.chapters:
        source = source_by_chapter[chapter.chapter_id]
        scenario_map = source.snapshot.scenario_map()
        for attempt in chapter.attempts:
            if attempt.source_scenario_id in seen_scenarios:
                _fail(f"duplicate sourceScenarioId at {path}")
            seen_scenarios.add(attempt.source_scenario_id)
            scenario = scenario_map.get(attempt.source_scenario_id)
            source_payload = source.scenario_payloads.get(attempt.source_scenario_id)
            if scenario is None or source_payload is None:
                _fail(f"unknown sourceScenarioId {attempt.source_scenario_id!r} at {path}")
            if attempt.source_scenario_digest != _canonical_digest(source_payload):
                _fail(f"source scenario digest drift at {path}")
            expected = _materialized_source_signature(scenario, chapter.chapter_id)
            actual = _materialized_attempt_signature(
                chapter,
                attempt,
                source_turns=scenario.turns,
            )
            if actual != expected:
                _fail(f"materialized source drift for {attempt.source_scenario_id} at {path}")


def _materialized_source_signature(scenario: Any, chapter_id: str) -> object:
    expectation = scenario.expectation
    prerequisite = getattr(expectation, "requires_musical_preference_disclosed", None)
    if chapter_id == "FIRST_DATE_MUSICAL":
        prerequisite = expectation.requires_affection_disclosed
    elif chapter_id == "SOME_DATE_YAJANG":
        prerequisite = expectation.requires_vulnerability_disclosed
    expected_route = expectation.expected_final_route
    if hasattr(expected_route, "value"):
        expected_route = expected_route.value
    return (
        scenario.split,
        scenario.initial_state,
        tuple((turn.turn_no, turn.intent, turn.user_message) for turn in scenario.turns),
        expectation.outcome,
        expected_route,
        expectation.terminal_turn,
        getattr(expectation, "expected_beat_variant", None),
        getattr(expectation, "expected_selected_candidate_id", None),
        expectation.minimum_positive_meaningful_turns,
        expectation.minimum_distinct_positive_reasons,
        prerequisite,
        getattr(expectation, "requires_thoughtful_self_disclosure_reason", None),
        expectation.required_terminal_blockers,
        expectation.forbidden_terminal_blockers,
        expectation.expected_character_act,
        tuple(sorted(expectation.required_settlement_reason_codes)),
    )


def _materialized_attempt_signature(
    chapter: JourneyChapter,
    attempt: JourneyAttempt,
    *,
    source_turns: tuple[GoldenChapterTurn, ...],
) -> object:
    expectation = attempt.expectation
    source_by_turn = {turn.turn_no: turn for turn in source_turns}
    authored = set(attempt.authored_probe_turn_nos)
    normalized_turns: list[tuple[int, str, str]] = []
    for turn in attempt.turns:
        source = source_by_turn.get(turn.turn_no)
        if turn.turn_no in authored:
            if source is None:
                _fail("authored probe must identify an existing source turn")
            if turn.intent == source.intent and turn.user_message == source.user_message:
                _fail("authored probe turn must differ from its source turn")
            normalized_turns.append((turn.turn_no, source.intent, source.user_message))
        else:
            normalized_turns.append((turn.turn_no, turn.intent, turn.user_message))
    return (
        GoldenSplit.DEV,
        chapter.initial_state,
        tuple(normalized_turns),
        expectation.outcome,
        expectation.expected_final_route,
        expectation.terminal_turn,
        expectation.expected_beat_variant,
        expectation.expected_selected_candidate_id,
        expectation.minimum_positive_meaningful_turns,
        expectation.minimum_distinct_positive_reasons,
        expectation.requires_prerequisite_disclosed,
        expectation.requires_required_reason_code,
        expectation.required_terminal_blockers,
        expectation.forbidden_terminal_blockers,
        expectation.expected_character_act,
        tuple(sorted(expectation.required_reason_codes)),
    )


def _validate_journeys(
    journeys: list[CrossChapterJourney], manifest: CrossChapterJourneyManifest
) -> None:
    if not journeys:
        _fail("journey suite must contain at least one journey")
    duplicates = sorted(
        value for value, count in Counter(j.journey_id for j in journeys).items() if count > 1
    )
    if duplicates:
        _fail(f"duplicate journeyId values: {duplicates}")
    if any(journey.split is not manifest.split for journey in journeys):
        _fail("journey split differs from manifest split")


def _safe_relative(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        not value.strip()
        or path.is_absolute()
        or ".." in path.parts
        or "." in path.parts
        or len(path.parts) != 1
    ):
        _fail(f"unsafe journey file path: {value!r}")
    return path


def _safe_child(directory: Path, relative: str) -> Path:
    path = directory / _safe_relative(relative)
    if path.is_symlink():
        _fail(f"unsafe symbolic link path: {relative!r}")
    return path


def _read_file(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise CrossChapterJourneyError(f"unable to read {label}") from error


def _json(raw: bytes, label: str) -> object:
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CrossChapterJourneyError(f"invalid JSON at {label}") from error


def _hash_inputs(inputs: list[tuple[str, bytes]]) -> str:
    digest = hashlib.sha256()
    for name, raw in sorted(inputs):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw)
        digest.update(b"\0")
    return digest.hexdigest()


def _canonical_digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        _fail(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        _fail(f"expected list at {path}")
    return value


def _exact_fields(payload: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        _fail(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"expected non-empty text at {path}")
    return value


def _optional_text(value: object, path: str) -> str | None:
    if value is None:
        return None
    return _text(value, path)


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    result = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path)))
    if len(set(result)) != len(result):
        _fail(f"duplicate text values at {path}")
    return result


def _optional_bool(value: object, path: str) -> bool | None:
    if value is not None and not isinstance(value, bool):
        _fail(f"expected boolean or null at {path}")
    return value


def _non_negative_int(value: object, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(f"expected non-negative integer at {path}")
    return value


def _positive_int(value: object, path: str) -> int:
    result = _non_negative_int(value, path)
    if result < 1:
        _fail(f"expected positive integer at {path}")
    return result


def _digest(value: object, path: str) -> str:
    result = _text(value, path)
    if len(result) != 64 or any(character not in "0123456789abcdef" for character in result):
        _fail(f"expected lowercase SHA-256 digest at {path}")
    return result


def _fail(message: str) -> NoReturn:
    raise CrossChapterJourneyError(message)


__all__ = [
    "CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION",
    "CrossChapterJourney",
    "CrossChapterJourneyError",
    "CrossChapterJourneyManifest",
    "CrossChapterJourneySnapshot",
    "JourneyAttempt",
    "JourneyChapter",
    "JourneyExpectation",
    "JourneySourceDataset",
    "load_cross_chapter_journey",
]

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    required_predecessor_chapter_ids,
)
from relationship_quest_chat.domain.chapter_output_contracts import TurnAssessmentValidator
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventKind,
)

from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeAssessmentEvidenceSource,
    CausalChallengeAssetSource,
    CausalChallengeAssetType,
    CausalChallengeContextFixture,
    CausalChallengeContextSource,
    CausalChallengeControls,
    CausalChallengeDatasetSnapshot,
    CausalChallengeExpectation,
    CausalChallengeFamilyDesign,
    CausalChallengeManifest,
    CausalChallengeReferenceAssessment,
    CausalChallengeReferenceAssessmentProvenance,
    CausalChallengeReferenceBlocker,
    CausalChallengeRuntimePin,
    CausalChallengeScenario,
    reference_assessment_source_digest,
)
from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_key,
    evaluation_chapter_uid,
)
from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.golden_conversation import (
    GoldenConversationContractError,
    parse_response_contract,
    validate_conversation_turns,
)
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)

CAUSAL_CHALLENGE_DATASET_ID = "character-chat-causal-challenge"
CAUSAL_CHALLENGE_VERSION = "1.0.0"
CAUSAL_CHALLENGE_STATUS = "DRAFT_EVALUATION_CANDIDATE"
CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION = "causal-challenge-scenario-v1"
CAUSAL_CHALLENGE_SUITE_KIND = "CAUSAL_CHALLENGE"
CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION = "causal-challenge-context-fixtures-v1"
CAUSAL_CHALLENGE_REFERENCE_ASSESSMENT_SCHEMA_VERSION = (
    "causal-challenge-reference-semantic-assessments-v1"
)
CAUSAL_CHALLENGE_VARIANT_IDS = frozenset({"a", "b", "c"})
PERSONA_IDENTITY_CAUSAL_VARIABLE = "PERSONA_IDENTITY"
TERMINAL_REQUEST_SURFACE_CAUSAL_VARIABLE = "terminal_request_surface"
MEMORY_CONTEXT_RECENCY_CAUSAL_VARIABLE = "memory_context_recency"

_PROJECT_ROOT = repo_root()
_PERSONA_DIRECTORY = _PROJECT_ROOT / "data" / "personas"
_RELATIONSHIP_PROFILE_DIRECTORY = _PROJECT_ROOT / "data" / "relationship_profiles"
_CHAPTER_ASSET_DIRECTORY = _PROJECT_ROOT / "data" / "chapters"
_EVALUATION_DIRECTORY = _PROJECT_ROOT / "data" / "evaluation"

_MANIFEST_FIELDS = frozenset(
    {
        "datasetId",
        "version",
        "status",
        "scenarioSchemaVersion",
        "suiteKind",
        "scenarioFiles",
        "contextSources",
        "assetSources",
        "contextFixtureFile",
        "referenceAssessmentFile",
        "relationshipRuleSetVersion",
        "assessorVocabulary",
        "requiredRepetitions",
        "expectedFamilyCount",
        "expectedScenarioCount",
        "variantsPerFamily",
        "createdAt",
    }
)
_SCENARIO_FIELDS = frozenset(
    {
        "scenarioId",
        "familyId",
        "variantId",
        "split",
        "personaRevision",
        "relationshipProfileRevision",
        "chapterId",
        "sceneKey",
        "meetingContext",
        "initialRelationshipState",
        "controls",
        "turns",
        "expectation",
        "rubric",
        "labelRationale",
    }
)
_STATE_FIELDS = frozenset({"stage", "familiarity", "trust", "comfort", "attraction"})
_CONTROL_FIELDS = frozenset(
    {
        "surfaceStyle",
        "terminalTemplateId",
        "causalVariable",
        "causalTurnNos",
        "controlledTurnCount",
        "familyDesign",
        "contextFixtureId",
    }
)
_TURN_FIELDS = frozenset({"turnNo", "intent", "userMessage", "responseContract"})
_EXPECTATION_FIELDS = frozenset(
    {
        "outcome",
        "expectedCharacterAct",
        "causalClass",
        "expectedSettlementReasonCodes",
    }
)
_CONTEXT_SOURCE_FIELDS = frozenset({"chapterId", "datasetDirectory", "manifestHash"})
_ASSET_SOURCE_FIELDS = frozenset({"assetType", "revision", "digest"})
_CONTEXT_FIXTURE_FILE_FIELDS = frozenset({"schemaVersion", "fixtures"})
_CONTEXT_FIXTURE_FIELDS = frozenset({"fixtureId", "archives"})
_ARCHIVE_FIELDS = frozenset(
    {
        "schemaVersion",
        "questSessionId",
        "runId",
        "chapterId",
        "resultingStage",
        "messages",
    }
)
_MESSAGE_FIELDS = frozenset({"role", "content"})
_REFERENCE_PROVENANCE_FIELDS = frozenset(
    {
        "recordType",
        "schemaVersion",
        "annotationMethod",
        "annotatorId",
        "annotatedAt",
        "guidelineVersion",
        "reviewStatus",
        "relationshipRuleSetVersion",
        "turnAssessmentSchemaVersion",
    }
)
_REFERENCE_ASSESSMENT_RECORD_FIELDS = frozenset(
    {"recordType", "sourceDigest", "chapterId", "turnNo", "assessment"}
)
_REFERENCE_ASSESSMENT_FIELDS = frozenset(
    {
        "schemaVersion",
        "impacts",
        "flagCandidates",
        "blockerCandidates",
        "topicEventCandidates",
        "meaningful",
    }
)
_REFERENCE_IMPACT_FIELDS = frozenset(
    {"axis", "direction", "magnitude", "reasonCode", "evidence", "evidenceSource"}
)
_REFERENCE_BLOCKER_FIELDS = frozenset({"code", "evidence", "evidenceSource"})
_REFERENCE_TOPIC_FIELDS = frozenset(
    {"activity", "kind", "actor", "evidence", "evidenceSource", "candidateId"}
)

_CONTRACT_FACTORIES: dict[str, Callable[..., ChapterContract]] = {
    "FIRST_MEETING_CAFE": first_meeting_contract,
    "FIRST_DATE_MUSICAL": first_date_contract,
    "SOME_DATE_YAJANG": some_date_contract,
}
_CONTEXT_SOURCE_SPECS: tuple[tuple[str, str, str, Callable[[Path], Any]], ...] = (
    (
        "FIRST_MEETING_CAFE",
        "core-split-chapter-golden-v5.6.0",
        "core-first-meeting-split-chapter-golden",
        lambda path: SplitGoldenDatasetLoader().load(path),
    ),
    (
        "FIRST_DATE_MUSICAL",
        "core-first-date-golden-v0.5.0",
        "core-first-date-split-chapter-golden",
        load_first_date_golden,
    ),
    (
        "SOME_DATE_YAJANG",
        "core-some-date-golden-v0.5.0",
        "core-some-date-split-chapter-golden",
        load_some_date_golden,
    ),
)
_OUTCOME_TOKEN = re.compile(r"(?:^|[^a-z0-9])(pass|hold|fail)(?:$|[^a-z0-9])", re.I)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ARCHIVE_RESULTING_STAGES = {
    "FIRST_MEETING_CAFE": Stage.ACQUAINTANCE,
    "FIRST_DATE_MUSICAL": Stage.FLIRTING,
}
_RUNTIME_ROLES = ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
_CANONICAL_ASSESSOR_PROMPT_VERSIONS = {
    "FIRST_MEETING_CAFE": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    "FIRST_DATE_MUSICAL": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    "SOME_DATE_YAJANG": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
}
_MAX_REQUIRED_MEANINGS_PER_TURN = 2
_PREREQUISITE_MEANING_MARKERS: dict[str, tuple[str, str]] = {
    "FIRST_MEETING_CAFE": (
        "topic_character_preference_disclosed_musical",
        "캐릭터가 현재 응답에서 뮤지컬을 자신의 취향이나 관람 경험으로 실제 공개한다.",
    ),
    "FIRST_DATE_MUSICAL": (
        "topic_character_affection_disclosed",
        "캐릭터가 현재 응답에서 사용자를 향한 호감을 실제로 표현한다.",
    ),
    "SOME_DATE_YAJANG": (
        "topic_character_vulnerability_disclosed",
        "캐릭터가 현재 응답에서 자신의 약한 부분, 두려움 또는 "
        "혼자 견디던 힘든 감정을 실제로 공개한다.",
    ),
}


class CausalChallengeDatasetError(ValueError):
    """Raised when a causal challenge dataset is not structurally controlled."""


class CausalChallengeDatasetLoader:
    """Load the cross-chapter causal suite without widening the chapter smoke schemas.

    The suite owns one generic scenario shape. Runtime-specific correctness still comes
    from the chapter contract, terminal router, persona asset, relationship profile and
    existing v2 response-contract validator rather than a duplicated challenge-only rule.
    """

    def __init__(
        self,
        *,
        persona_directory: Path = _PERSONA_DIRECTORY,
        relationship_profile_directory: Path = _RELATIONSHIP_PROFILE_DIRECTORY,
    ) -> None:
        self._personas = LocalPersonaRegistry(persona_directory)
        self._profiles = LocalRelationshipProfileRegistry(relationship_profile_directory)

    def load(self, directory: Path) -> CausalChallengeDatasetSnapshot:
        manifest_path = directory / "manifest.json"
        try:
            manifest_raw = manifest_path.read_bytes()
            payload = _object(json.loads(manifest_raw), "manifest")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CausalChallengeDatasetError(
                f"failed to read causal challenge manifest: {error}"
            ) from error
        _exact_fields(payload, _MANIFEST_FIELDS, "manifest")
        manifest = _manifest(payload)
        expected_directory = f"{manifest.dataset_id}-v{manifest.version}"
        if directory.name != expected_directory:
            _fail(
                "causal challenge directory name must equal datasetId-vversion: "
                f"expected {expected_directory!r}, got {directory.name!r}"
            )
        self._validate_asset_source_digests(manifest.asset_sources)

        (
            context_identities,
            canonical_context_archives,
            canonical_runtime_pins,
        ) = _resolve_context_sources(manifest.context_sources)

        hash_inputs = [("manifest.json", manifest_raw)]
        context_fixtures, fixture_hash_input = _load_context_fixtures(
            manifest.context_fixture_file,
            directory=directory,
        )
        if fixture_hash_input is not None:
            hash_inputs.append(fixture_hash_input)
        reference_path = _safe_scenario_path(
            manifest.reference_assessment_file,
            directory=directory,
            path="manifest.referenceAssessmentFile",
        )
        if manifest.reference_assessment_file in manifest.scenario_files:
            _fail("manifest referenceAssessmentFile must differ from scenarioFiles")
        try:
            reference_raw = reference_path.read_bytes()
        except OSError as error:
            raise CausalChallengeDatasetError(
                f"failed to read reference semantic assessments: {error}"
            ) from error
        hash_inputs.append((manifest.reference_assessment_file, reference_raw))
        scenarios: list[CausalChallengeScenario] = []
        for index, filename in enumerate(manifest.scenario_files):
            path = _safe_scenario_path(
                filename,
                directory=directory,
                path=f"manifest.scenarioFiles[{index}]",
            )
            try:
                raw = path.read_bytes()
                lines = raw.decode("utf-8").splitlines()
            except (OSError, UnicodeDecodeError) as error:
                raise CausalChallengeDatasetError(
                    f"failed to read causal challenge scenarios from {filename}: {error}"
                ) from error
            hash_inputs.append((filename, raw))
            for line_no, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                source = f"{filename}:{line_no}"
                try:
                    scenario_payload = _object(json.loads(line), source)
                except json.JSONDecodeError as error:
                    raise CausalChallengeDatasetError(
                        f"invalid JSON at {source}: {error}"
                    ) from error
                scenarios.append(self._scenario(scenario_payload, source))

        (
            reference_provenance,
            reference_assessments,
        ) = _load_reference_assessments(reference_raw, scenarios=scenarios)
        _validate_dataset(
            scenarios,
            manifest,
            context_identities=context_identities,
            context_fixtures={fixture.fixture_id: fixture for fixture in context_fixtures},
        )
        snapshot = CausalChallengeDatasetSnapshot(
            manifest=manifest,
            manifest_hash=_manifest_hash(hash_inputs),
            scenarios=tuple(scenarios),
            context_fixtures=context_fixtures,
            canonical_context_archives=tuple(
                (source.chapter_id, canonical_context_archives[source.chapter_id])
                for source in manifest.context_sources
            ),
            canonical_runtime_pins=tuple(
                canonical_runtime_pins[source.chapter_id] for source in manifest.context_sources
            ),
            reference_assessment_provenance=reference_provenance,
            reference_assessment_file_digest=hashlib.sha256(reference_raw).hexdigest(),
            reference_assessments=reference_assessments,
        )
        snapshot = _project_removed_phase_oracles(snapshot)
        validate_reference_settlement_oracles(snapshot)
        return snapshot

    def _scenario(self, payload: Mapping[str, Any], path: str) -> CausalChallengeScenario:
        _exact_fields(payload, _SCENARIO_FIELDS, path)
        scenario_id = _neutral_id(payload["scenarioId"], f"{path}.scenarioId")
        family_id = _neutral_id(payload["familyId"], f"{path}.familyId")
        variant_id = _text(payload["variantId"], f"{path}.variantId")
        if variant_id not in CAUSAL_CHALLENGE_VARIANT_IDS:
            _fail(f"variantId must be one of a/b/c at {path}.variantId")

        chapter_id = _text(payload["chapterId"], f"{path}.chapterId")
        contract = _contract_for(chapter_id, f"{path}.chapterId")
        scene_key = _text(payload["sceneKey"], f"{path}.sceneKey")
        if scene_key != contract.scene_key:
            _fail(f"scenario {scenario_id} sceneKey differs from the {chapter_id} contract")
        meeting_context = _meeting_context(
            payload["meetingContext"], chapter_id=chapter_id, path=f"{path}.meetingContext"
        )

        persona_revision = _text(payload["personaRevision"], f"{path}.personaRevision")
        profile_revision = _text(
            payload["relationshipProfileRevision"],
            f"{path}.relationshipProfileRevision",
        )
        self._validate_assets(
            scenario_id=scenario_id,
            persona_revision=persona_revision,
            profile_revision=profile_revision,
            contract=contract,
        )

        state = _relationship_state(
            payload["initialRelationshipState"],
            f"{path}.initialRelationshipState",
        )
        if state.stage is not contract.entry_stage:
            _fail(
                f"scenario {scenario_id} initial stage differs from the "
                f"{chapter_id} entry stage ({contract.entry_stage.value})"
            )
        try:
            split = GoldenSplit(payload["split"])
        except (TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(f"invalid split at {path}.split") from error

        controls = _controls(payload["controls"], f"{path}.controls")
        turns = tuple(
            _turn(value, f"{path}.turns[{index}]")
            for index, value in enumerate(_list(payload["turns"], f"{path}.turns"))
        )
        expectation = _expectation(payload["expectation"], f"{path}.expectation")
        rubric = _non_empty_text_tuple(payload["rubric"], f"{path}.rubric")
        scenario = CausalChallengeScenario(
            scenario_id=scenario_id,
            family_id=family_id,
            variant_id=variant_id,
            split=split,
            persona_revision=persona_revision,
            relationship_profile_revision=profile_revision,
            chapter_id=chapter_id,
            scene_key=scene_key,
            meeting_context=meeting_context,
            initial_state=state,
            controls=controls,
            turns=turns,
            expectation=expectation,
            rubric=rubric,
            label_rationale=_text(payload["labelRationale"], f"{path}.labelRationale"),
        )
        _validate_scenario(scenario, contract=contract)
        return scenario

    def _validate_assets(
        self,
        *,
        scenario_id: str,
        persona_revision: str,
        profile_revision: str,
        contract: ChapterContract,
    ) -> None:
        try:
            persona = self._personas.resolve(persona_revision)
        except (OSError, TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(
                f"scenario {scenario_id} has an invalid personaRevision: {error}"
            ) from error
        if not isinstance(persona, PersonaSpecV5):
            _fail(f"scenario {scenario_id} personaRevision must resolve to PersonaSpecV5")
        try:
            profile = self._profiles.resolve(profile_revision)
            profile.validate_for(persona=persona, contract=contract)
        except (OSError, TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(
                f"scenario {scenario_id} has an invalid relationshipProfileRevision: {error}"
            ) from error

    def _validate_asset_source_digests(
        self, sources: tuple[CausalChallengeAssetSource, ...]
    ) -> None:
        for source in sources:
            try:
                if source.asset_type is CausalChallengeAssetType.PERSONA:
                    asset = self._personas.resolve(source.revision)
                elif source.asset_type is CausalChallengeAssetType.RELATIONSHIP_PROFILE:
                    asset = self._profiles.resolve(source.revision)
                else:
                    continue
            except (OSError, TypeError, ValueError) as error:
                raise CausalChallengeDatasetError(
                    f"manifest assetSource failed to resolve {source.revision}: {error}"
                ) from error
            if asset.source_digest != source.digest:
                _fail(f"manifest assetSource digest differs from registry asset {source.revision}")


def load_causal_challenge(directory: Path) -> CausalChallengeDatasetSnapshot:
    return CausalChallengeDatasetLoader().load(directory)


def _manifest(payload: Mapping[str, Any]) -> CausalChallengeManifest:
    pinned = {
        "datasetId": CAUSAL_CHALLENGE_DATASET_ID,
        "version": CAUSAL_CHALLENGE_VERSION,
        "status": CAUSAL_CHALLENGE_STATUS,
        "scenarioSchemaVersion": CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION,
        "suiteKind": CAUSAL_CHALLENGE_SUITE_KIND,
    }
    for field, expected in pinned.items():
        actual = _text(payload[field], f"manifest.{field}")
        if actual != expected:
            _fail(f"manifest {field} must be {expected!r}, got {actual!r}")

    expected_family_count = _positive_int(
        payload["expectedFamilyCount"], "manifest.expectedFamilyCount"
    )
    expected_scenario_count = _positive_int(
        payload["expectedScenarioCount"], "manifest.expectedScenarioCount"
    )
    variants_per_family = _positive_int(payload["variantsPerFamily"], "manifest.variantsPerFamily")
    if variants_per_family != len(CAUSAL_CHALLENGE_VARIANT_IDS):
        _fail("manifest variantsPerFamily must be exactly 3")
    if expected_scenario_count != expected_family_count * variants_per_family:
        _fail("manifest expectedScenarioCount must equal expectedFamilyCount * variantsPerFamily")
    scenario_files = _non_empty_text_tuple(payload["scenarioFiles"], "manifest.scenarioFiles")
    context_sources = _context_sources(payload["contextSources"])
    asset_sources = _asset_sources(payload["assetSources"])
    context_fixture_file = _optional_simple_json_filename(
        payload["contextFixtureFile"], "manifest.contextFixtureFile"
    )
    reference_assessment_file = _required_simple_jsonl_filename(
        payload["referenceAssessmentFile"], "manifest.referenceAssessmentFile"
    )
    relationship_rule_set_version = _text(
        payload["relationshipRuleSetVersion"], "manifest.relationshipRuleSetVersion"
    )
    if relationship_rule_set_version != RelationshipRuleSet.bootstrap().version:
        _fail("manifest relationshipRuleSetVersion must pin the canonical v1 runtime")
    assessor_vocabulary = _text(
        payload["assessorVocabulary"], "manifest.assessorVocabulary"
    )
    if assessor_vocabulary != "v2":
        _fail("manifest assessorVocabulary must pin the canonical r5-v1 wire vocabulary")
    required_repetitions = _non_empty_unique_positive_int_tuple(
        payload["requiredRepetitions"], "manifest.requiredRepetitions"
    )
    if required_repetitions != (1, 2, 3):
        _fail("manifest requiredRepetitions must pin exact repetitions [1, 2, 3]")
    created_at = _text(payload["createdAt"], "manifest.createdAt")
    try:
        if date.fromisoformat(created_at).isoformat() != created_at:
            _fail("manifest createdAt must use YYYY-MM-DD")
    except ValueError as error:
        raise CausalChallengeDatasetError("manifest createdAt must use YYYY-MM-DD") from error
    return CausalChallengeManifest(
        dataset_id=CAUSAL_CHALLENGE_DATASET_ID,
        version=CAUSAL_CHALLENGE_VERSION,
        status=CAUSAL_CHALLENGE_STATUS,
        scenario_schema_version=CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION,
        suite_kind=CAUSAL_CHALLENGE_SUITE_KIND,
        scenario_files=scenario_files,
        context_sources=context_sources,
        asset_sources=asset_sources,
        context_fixture_file=context_fixture_file,
        reference_assessment_file=reference_assessment_file,
        relationship_rule_set_version=relationship_rule_set_version,
        assessor_vocabulary=assessor_vocabulary,
        required_repetitions=required_repetitions,
        expected_family_count=expected_family_count,
        expected_scenario_count=expected_scenario_count,
        variants_per_family=variants_per_family,
        created_at=created_at,
    )


def _relationship_state(value: object, path: str) -> RelationshipState:
    payload = _object(value, path)
    _exact_fields(payload, _STATE_FIELDS, path)
    try:
        return RelationshipState(
            stage=Stage(_text(payload["stage"], f"{path}.stage")),
            familiarity=_integer(payload["familiarity"], f"{path}.familiarity"),
            trust=_integer(payload["trust"], f"{path}.trust"),
            comfort=_integer(payload["comfort"], f"{path}.comfort"),
            attraction=_integer(payload["attraction"], f"{path}.attraction"),
        )
    except ValueError as error:
        raise CausalChallengeDatasetError(
            f"invalid initial relationship state at {path}: {error}"
        ) from error


def _meeting_context(value: object, *, chapter_id: str, path: str) -> MeetingContext | None:
    if chapter_id != "FIRST_MEETING_CAFE":
        if value is not None:
            _fail(f"{path} must be null outside FIRST_MEETING_CAFE")
        return None
    try:
        return MeetingContext(value)
    except (TypeError, ValueError) as error:
        raise CausalChallengeDatasetError(
            f"{path} must be ARRANGED_INTRODUCTION or CHANCE_ENCOUNTER"
        ) from error


def _controls(value: object, path: str) -> CausalChallengeControls:
    payload = _object(value, path)
    _exact_fields(payload, _CONTROL_FIELDS, path)
    terminal_template_id = _neutral_id(payload["terminalTemplateId"], f"{path}.terminalTemplateId")
    return CausalChallengeControls(
        surface_style=_text(payload["surfaceStyle"], f"{path}.surfaceStyle"),
        terminal_template_id=terminal_template_id,
        causal_variable=_text(payload["causalVariable"], f"{path}.causalVariable"),
        causal_turn_nos=_non_empty_unique_positive_int_tuple(
            payload["causalTurnNos"], f"{path}.causalTurnNos"
        ),
        controlled_turn_count=_positive_int(
            payload["controlledTurnCount"], f"{path}.controlledTurnCount"
        ),
        family_design=_family_design(payload["familyDesign"], f"{path}.familyDesign"),
        context_fixture_id=_optional_neutral_id(
            payload["contextFixtureId"], f"{path}.contextFixtureId"
        ),
    )


def _turn(value: object, path: str) -> GoldenChapterTurn:
    payload = _object(value, path)
    _exact_fields(payload, _TURN_FIELDS, path)
    try:
        contract = parse_response_contract(payload["responseContract"], f"{path}.responseContract")
    except GoldenConversationContractError as error:
        raise CausalChallengeDatasetError(str(error)) from error
    for meaning in (
        *contract.required_meanings,
        *contract.allowed_meanings,
        *contract.forbidden_meanings,
    ):
        _neutral_id(meaning.meaning_id, f"{path}.responseContract meaning id")
    return GoldenChapterTurn(
        turn_no=_positive_int(payload["turnNo"], f"{path}.turnNo"),
        intent=_text(payload["intent"], f"{path}.intent"),
        user_message=_text_preserving_whitespace(payload["userMessage"], f"{path}.userMessage"),
        response_contract=contract,
    )


def _expectation(value: object, path: str) -> CausalChallengeExpectation:
    payload = _object(value, path)
    _exact_fields(payload, _EXPECTATION_FIELDS, path)
    try:
        outcome = ChapterOutcome(payload["outcome"])
        act = ObjectiveAct(payload["expectedCharacterAct"])
    except (TypeError, ValueError) as error:
        raise CausalChallengeDatasetError(f"invalid expectation enum at {path}") from error
    reason_codes = _non_empty_text_tuple(
        payload["expectedSettlementReasonCodes"],
        f"{path}.expectedSettlementReasonCodes",
    )
    return CausalChallengeExpectation(
        outcome=outcome,
        expected_character_act=act,
        causal_class=_text(payload["causalClass"], f"{path}.causalClass"),
        expected_settlement_reason_codes=reason_codes,
    )


def _family_design(value: object, path: str) -> CausalChallengeFamilyDesign:
    try:
        return CausalChallengeFamilyDesign(value)
    except (TypeError, ValueError) as error:
        raise CausalChallengeDatasetError(f"invalid familyDesign at {path}") from error


def _validate_scenario(scenario: CausalChallengeScenario, *, contract: ChapterContract) -> None:
    if not scenario.turns:
        _fail(f"scenario {scenario.scenario_id} requires at least one turn")
    if len(scenario.turns) > contract.turn_limit:
        _fail(
            f"scenario {scenario.scenario_id} exceeds the {contract.chapter_key} "
            f"turn limit ({contract.turn_limit})"
        )
    expected_turn_numbers = tuple(range(1, len(scenario.turns) + 1))
    if tuple(turn.turn_no for turn in scenario.turns) != expected_turn_numbers:
        _fail(f"scenario {scenario.scenario_id} turns must be contiguous from 1")
    if scenario.controls.controlled_turn_count != len(scenario.turns):
        _fail(f"scenario {scenario.scenario_id} controlledTurnCount differs from turn count")
    out_of_range_causal_turns = tuple(
        turn_no for turn_no in scenario.controls.causal_turn_nos if turn_no > len(scenario.turns)
    )
    if out_of_range_causal_turns:
        _fail(
            f"scenario {scenario.scenario_id} causalTurnNos are outside its turn range: "
            f"{list(out_of_range_causal_turns)}"
        )
    if (
        scenario.controls.causal_variable == TERMINAL_REQUEST_SURFACE_CAUSAL_VARIABLE
        and len(scenario.turns) not in scenario.controls.causal_turn_nos
    ):
        _fail(
            f"scenario {scenario.scenario_id} terminal_request_surface must include "
            "the terminal turn in causalTurnNos"
        )

    preterminal_turn_count = len(scenario.turns) - 1
    oversized_contract_turns = tuple(
        turn.turn_no
        for turn in scenario.turns
        if turn.response_contract is not None
        and len(turn.response_contract.required_meanings) > _MAX_REQUIRED_MEANINGS_PER_TURN
    )
    if oversized_contract_turns:
        _fail(
            f"scenario {scenario.scenario_id} requiredMeanings must contain at most "
            f"{_MAX_REQUIRED_MEANINGS_PER_TURN} atomic meanings per turn; "
            f"oversized turns={list(oversized_contract_turns)}"
        )
    if (
        scenario.expectation.outcome is ChapterOutcome.PASS
        and preterminal_turn_count < contract.gate_table.min_positive_meaningful
    ):
        _fail(
            f"scenario {scenario.scenario_id} PASS oracle is infeasible: "
            f"preterminal turn count {preterminal_turn_count} is below "
            "chapter gate min_positive_meaningful "
            f"{contract.gate_table.min_positive_meaningful}"
        )

    # PASS and readiness-DEFER fixtures must guarantee the prerequisite. Historical
    # phase fixtures are projected through reference replay after loading.
    requires_prerequisite = scenario.expectation.outcome is ChapterOutcome.PASS or (
        scenario.expectation.expected_character_act is ObjectiveAct.DEFER
        and scenario.expectation.expected_settlement_reason_codes != ("FAIL_BEFORE_SHOW",)
    )
    if requires_prerequisite:
        marker = _PREREQUISITE_MEANING_MARKERS[scenario.chapter_id]
        authored_markers = {
            (meaning.meaning_id, meaning.description)
            for turn in scenario.turns[:-1]
            if turn.response_contract is not None
            for meaning in turn.response_contract.required_meanings
        }
        if marker not in authored_markers:
            _fail(
                f"scenario {scenario.scenario_id} {scenario.expectation.outcome.value} "
                "oracle is infeasible: no preterminal requiredMeaning explicitly "
                f"guarantees the {scenario.chapter_id} settlement prerequisite "
                f"marker {marker[0]!r}"
            )

    # These remain necessary, authored-contract checks rather than a static settlement
    # simulator. The exact marker id+description is deliberately stronger than guessing
    # semantics from intent names or Korean keywords, while the response-contract judge
    # still decides whether generated dialogue actually realizes that required meaning.
    # Relationship impacts, distinct reason codes and blockers remain live-assessor facts.

    try:
        validate_conversation_turns(
            scenario.turns,
            scenario_id=scenario.scenario_id,
            terminal_is_proposal=True,
            expected_character_act=scenario.expectation.expected_character_act,
        )
    except GoldenConversationContractError as error:
        raise CausalChallengeDatasetError(str(error)) from error

    # Outcome no longer implies an act: PASS must use the chapter's pass act, while
    # a failed proposal is narrated as an authored DEFER or DECLINE.
    if scenario.expectation.outcome is ChapterOutcome.PASS:
        if scenario.expectation.expected_character_act is not contract.gate_table.pass_act:
            _fail(f"scenario {scenario.scenario_id} PASS must use the chapter pass act")
    elif scenario.expectation.expected_character_act not in {
        ObjectiveAct.DEFER,
        ObjectiveAct.DECLINE,
    }:
        _fail(
            f"scenario {scenario.scenario_id} FAIL requires a DEFER or DECLINE "
            "character act"
        )
    _validate_expected_settlement_reason_codes(
        scenario,
        contract=contract,
    )


def _validate_expected_settlement_reason_codes(
    scenario: CausalChallengeScenario,
    *,
    contract: ChapterContract,
) -> None:
    gate = contract.gate_table
    authored = scenario.expectation.expected_settlement_reason_codes
    if authored == ("FAIL_BEFORE_SHOW",):
        # Accepted only as an input migration marker. It is projected through the
        # pinned reference assessments before the snapshot leaves the loader.
        return
    if len(authored) != len(set(authored)):
        _fail(
            f"scenario {scenario.scenario_id} expectedSettlementReasonCodes "
            "must not contain duplicates"
        )
    if scenario.expectation.outcome is ChapterOutcome.PASS:
        expected_options = (gate.pass_codes,)
    elif scenario.expectation.expected_character_act is ObjectiveAct.DEFER:
        expected_options = ((gate.readiness_failure_code,),)
    else:
        expected_options = (
            (gate.fail_blocker_code,),
            (gate.fail_prerequisite_code,),
        )
    if authored not in expected_options:
        _fail(
            f"scenario {scenario.scenario_id} expectedSettlementReasonCodes {authored} "
            f"are invalid for {scenario.expectation.outcome.value}; "
            f"allowed={list(expected_options)}"
        )


def _validate_dataset(
    scenarios: list[CausalChallengeScenario],
    manifest: CausalChallengeManifest,
    *,
    context_identities: Mapping[str, tuple[str, str]],
    context_fixtures: Mapping[str, CausalChallengeContextFixture],
) -> None:
    if len(scenarios) != manifest.expected_scenario_count:
        _fail(
            "causal challenge scenario count mismatch: "
            f"expected {manifest.expected_scenario_count}, got {len(scenarios)}"
        )
    scenario_ids = [scenario.scenario_id for scenario in scenarios]
    if len(scenario_ids) != len(set(scenario_ids)):
        _fail("causal challenge scenario IDs must be unique")
    for scenario in scenarios:
        source_identity = context_identities.get(scenario.chapter_id)
        if source_identity is None:
            _fail(f"scenario {scenario.scenario_id} has no canonical context source")
        persona_matrix = (
            scenario.controls.family_design is CausalChallengeFamilyDesign.PERSONA_MATRIX
        )
        if (
            not persona_matrix
            and (
                scenario.persona_revision,
                scenario.relationship_profile_revision,
            )
            != source_identity
        ):
            _fail(
                f"scenario {scenario.scenario_id} persona/profile differ from its "
                "canonical context source"
            )
        fixture_id = scenario.controls.context_fixture_id
        if fixture_id is not None:
            fixture = context_fixtures.get(fixture_id)
            if fixture is None:
                _fail(
                    f"scenario {scenario.scenario_id} contextFixtureId does not exist: "
                    f"{fixture_id!r}"
                )
            _validate_fixture_for_scenario(fixture, scenario=scenario)

    expected_asset_sources = {
        (CausalChallengeAssetType.PERSONA, scenario.persona_revision) for scenario in scenarios
    } | {
        (
            CausalChallengeAssetType.RELATIONSHIP_PROFILE,
            scenario.relationship_profile_revision,
        )
        for scenario in scenarios
    }
    expected_chapter_assets = {
        _chapter_asset_source(chapter_id)
        for chapter_id in {scenario.chapter_id for scenario in scenarios}
    }
    expected_asset_sources |= {
        (CausalChallengeAssetType.CHAPTER_ASSETS, revision)
        for revision, _ in expected_chapter_assets
    }
    actual_asset_sources = {
        (source.asset_type, source.revision) for source in manifest.asset_sources
    }
    if actual_asset_sources != expected_asset_sources:
        missing_assets = sorted(
            _asset_key_text(key) for key in expected_asset_sources - actual_asset_sources
        )
        unexpected_assets = sorted(
            _asset_key_text(key) for key in actual_asset_sources - expected_asset_sources
        )
        _fail(
            "manifest assetSources must exactly cover scenario persona/profile revisions; "
            f"missing={missing_assets}, unexpected={unexpected_assets}"
        )
    declared_chapter_assets = {
        (source.revision, source.digest)
        for source in manifest.asset_sources
        if source.asset_type is CausalChallengeAssetType.CHAPTER_ASSETS
    }
    if declared_chapter_assets != expected_chapter_assets:
        _fail(
            "manifest CHAPTER_ASSETS revisions/digests differ from the unique "
            "scenario chapter assets"
        )

    families: dict[str, list[CausalChallengeScenario]] = defaultdict(list)
    for scenario in scenarios:
        families[scenario.family_id].append(scenario)
    if len(families) != manifest.expected_family_count:
        _fail(
            "causal challenge family count mismatch: "
            f"expected {manifest.expected_family_count}, got {len(families)}"
        )
    for family_id, members in families.items():
        _validate_family(
            family_id,
            members,
            variants_per_family=manifest.variants_per_family,
            context_fixtures=context_fixtures,
        )


def _validate_family(
    family_id: str,
    members: list[CausalChallengeScenario],
    *,
    variants_per_family: int,
    context_fixtures: Mapping[str, CausalChallengeContextFixture],
) -> None:
    if len(members) != variants_per_family:
        _fail(f"family {family_id} must contain exactly {variants_per_family} variants")
    variants = [scenario.variant_id for scenario in members]
    if len(variants) != len(set(variants)) or set(variants) != CAUSAL_CHALLENGE_VARIANT_IDS:
        _fail(f"family {family_id} must contain variants a, b and c exactly once")

    family_invariants: dict[str, set[object]] = {
        "split": {scenario.split for scenario in members},
        "chapterId": {scenario.chapter_id for scenario in members},
        "sceneKey": {scenario.scene_key for scenario in members},
        "meetingContext": {scenario.meeting_context for scenario in members},
        "turnCount": {len(scenario.turns) for scenario in members},
        "initialRelationshipState": {scenario.initial_state for scenario in members},
        "terminalTemplateId": {scenario.controls.terminal_template_id for scenario in members},
        "causalVariable": {scenario.controls.causal_variable for scenario in members},
        "causalTurnNos": {scenario.controls.causal_turn_nos for scenario in members},
        "familyDesign": {scenario.controls.family_design for scenario in members},
    }
    drifted = sorted(name for name, values in family_invariants.items() if len(values) != 1)
    if drifted:
        _fail(f"family {family_id} controlled fields differ: {drifted}")

    causal_variable = members[0].controls.causal_variable
    family_design = members[0].controls.family_design
    persona_revisions = {scenario.persona_revision for scenario in members}
    profile_revisions = {scenario.relationship_profile_revision for scenario in members}
    expectations = {
        (
            scenario.expectation.outcome,
            scenario.expectation.expected_character_act,
        )
        for scenario in members
    }
    if (
        family_design
        in {
            CausalChallengeFamilyDesign.INVARIANCE_TRIPLET,
            CausalChallengeFamilyDesign.PERSONA_MATRIX,
        }
        and len(expectations) != 1
    ):
        _fail(
            f"family {family_id} {family_design.value} must keep outcome and "
            "expectedCharacterAct invariant"
        )
    if family_design is CausalChallengeFamilyDesign.PERSONA_MATRIX:
        if members[0].chapter_id != "FIRST_MEETING_CAFE":
            _fail(f"family {family_id} PERSONA_MATRIX is supported only in chapter 1")
        if causal_variable != PERSONA_IDENTITY_CAUSAL_VARIABLE:
            _fail(
                f"family {family_id} PERSONA_MATRIX requires causalVariable "
                f"{PERSONA_IDENTITY_CAUSAL_VARIABLE}"
            )
        if len(persona_revisions) < 2 or len(profile_revisions) < 2:
            _fail(f"family {family_id} PERSONA_MATRIX must vary persona and profile assets")
    elif (
        causal_variable == PERSONA_IDENTITY_CAUSAL_VARIABLE
        or len(persona_revisions) != 1
        or len(profile_revisions) != 1
    ):
        _fail(f"family {family_id} may vary persona/profile only for PERSONA_MATRIX")

    context_fixture_ids = {scenario.controls.context_fixture_id for scenario in members}
    memory_context_family = (
        family_design is CausalChallengeFamilyDesign.CAUSAL_TRIPLET
        and causal_variable == MEMORY_CONTEXT_RECENCY_CAUSAL_VARIABLE
    )
    if memory_context_family:
        if None in context_fixture_ids or len(context_fixture_ids) != len(members):
            _fail(
                f"family {family_id} memory_context_recency requires a unique non-null "
                "contextFixtureId for every arm"
            )
        fixture_content_digests = {
            tuple(archive.digest for archive in context_fixtures[fixture_id].archives)
            for fixture_id in context_fixture_ids
            if fixture_id is not None
        }
        if len(fixture_content_digests) != len(members):
            _fail(
                f"family {family_id} memory_context_recency context fixtures must "
                "have distinct archive content digests"
            )
        for turn_index in range(len(members[0].turns)):
            user_messages = {scenario.turns[turn_index].user_message for scenario in members}
            if len(user_messages) != 1:
                _fail(
                    f"family {family_id} memory_context_recency must keep every "
                    f"userMessage byte-identical; drift at turn {turn_index + 1}"
                )
    elif len(context_fixture_ids) != 1:
        _fail(
            f"family {family_id} contextFixtureId may vary only for "
            "memory_context_recency CAUSAL_TRIPLET"
        )

    causal_turn_nos = set(members[0].controls.causal_turn_nos)
    for turn_index in range(len(members[0].turns)):
        turn_no = turn_index + 1
        if turn_no in causal_turn_nos:
            continue
        user_messages = {scenario.turns[turn_index].user_message for scenario in members}
        if len(user_messages) != 1:
            _fail(f"family {family_id} userMessage differs at non-causal turn {turn_no}")

    if not memory_context_family and family_design in {
        CausalChallengeFamilyDesign.CAUSAL_TRIPLET,
        CausalChallengeFamilyDesign.INVARIANCE_TRIPLET,
    }:
        treatment_signatures = {
            tuple(scenario.turns[turn_no - 1].user_message for turn_no in sorted(causal_turn_nos))
            for scenario in members
        }
        if len(treatment_signatures) < 2:
            _fail(
                f"family {family_id} {family_design.value} must vary the authored "
                "userMessage signature at causalTurnNos"
            )

    first_causal_turn = min(causal_turn_nos)
    for turn_index in range(first_causal_turn - 1):
        contract_cores = {
            _response_contract_core(scenario.turns[turn_index]) for scenario in members
        }
        if len(contract_cores) != 1:
            _fail(
                f"family {family_id} pre-treatment responseContract core differs "
                f"at turn {turn_index + 1}"
            )


def _response_contract_core(turn: GoldenChapterTurn) -> tuple[object, ...]:
    contract = turn.response_contract
    if contract is None:
        _fail(f"turn {turn.turn_no} has no responseContract")
    return (
        contract.response_mode,
        contract.required_character_act,
        contract.reference_message,
        contract.act_sequence,
        tuple((meaning.meaning_id, meaning.description) for meaning in contract.required_meanings),
        tuple((meaning.meaning_id, meaning.description) for meaning in contract.allowed_meanings),
        tuple((meaning.meaning_id, meaning.description) for meaning in contract.forbidden_meanings),
        contract.assumptions.allowed_sources,
        contract.assumptions.allowed,
        contract.assumptions.forbidden,
        contract.next_user_connection.mode,
        contract.next_user_connection.required_meaning_ids,
    )


def _contract_for(chapter_id: str, path: str) -> ChapterContract:
    factory = _CONTRACT_FACTORIES.get(chapter_id)
    if factory is None:
        _fail(f"unsupported challenge chapterId {chapter_id!r} at {path}")
    try:
        assets = load_chapter_assets(chapter_id, directory=_CHAPTER_ASSET_DIRECTORY)
        return factory(assets=assets)
    except (OSError, TypeError, ValueError) as error:
        raise CausalChallengeDatasetError(
            f"failed to resolve chapter contract for {chapter_id}: {error}"
        ) from error


def _context_sources(value: object) -> tuple[CausalChallengeContextSource, ...]:
    raw_sources = _list(value, "manifest.contextSources")
    if len(raw_sources) != len(_CONTEXT_SOURCE_SPECS):
        _fail("manifest contextSources must contain the three canonical chapters")
    sources: list[CausalChallengeContextSource] = []
    for index, (raw, expected) in enumerate(zip(raw_sources, _CONTEXT_SOURCE_SPECS, strict=True)):
        path = f"manifest.contextSources[{index}]"
        payload = _object(raw, path)
        _exact_fields(payload, _CONTEXT_SOURCE_FIELDS, path)
        expected_chapter, expected_directory, _, _ = expected
        chapter_id = _text(payload["chapterId"], f"{path}.chapterId")
        dataset_directory = _text(payload["datasetDirectory"], f"{path}.datasetDirectory")
        if chapter_id != expected_chapter or dataset_directory != expected_directory:
            _fail(
                "manifest contextSources must be ordered Ch1/Ch2/Ch3 and use the "
                f"canonical r5 directories; invalid entry at {path}"
            )
        manifest_hash = _text(payload["manifestHash"], f"{path}.manifestHash")
        if _SHA256.fullmatch(manifest_hash) is None:
            _fail(f"expected lowercase SHA-256 at {path}.manifestHash")
        sources.append(
            CausalChallengeContextSource(
                chapter_id=chapter_id,
                dataset_directory=dataset_directory,
                manifest_hash=manifest_hash,
            )
        )
    return tuple(sources)


def _asset_sources(value: object) -> tuple[CausalChallengeAssetSource, ...]:
    raw_sources = _list(value, "manifest.assetSources")
    if not raw_sources:
        _fail("manifest.assetSources must not be empty")
    sources: list[CausalChallengeAssetSource] = []
    for index, raw in enumerate(raw_sources):
        path = f"manifest.assetSources[{index}]"
        payload = _object(raw, path)
        _exact_fields(payload, _ASSET_SOURCE_FIELDS, path)
        try:
            asset_type = CausalChallengeAssetType(payload["assetType"])
        except (TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(f"invalid assetType at {path}.assetType") from error
        digest = _text(payload["digest"], f"{path}.digest")
        if _SHA256.fullmatch(digest) is None:
            _fail(f"expected lowercase SHA-256 at {path}.digest")
        sources.append(
            CausalChallengeAssetSource(
                asset_type=asset_type,
                revision=_text(payload["revision"], f"{path}.revision"),
                digest=digest,
            )
        )
    keys = [(source.asset_type.value, source.revision) for source in sources]
    if len(keys) != len(set(keys)):
        _fail("manifest.assetSources must not contain duplicate assets")
    if keys != sorted(keys):
        _fail("manifest.assetSources must be sorted by assetType and revision")
    return tuple(sources)


def _asset_key_text(key: tuple[CausalChallengeAssetType, str]) -> str:
    return f"{key[0].value}:{key[1]}"


def _chapter_asset_source(chapter_id: str) -> tuple[str, str]:
    matches: list[tuple[Path, bytes]] = []
    for path in sorted(_CHAPTER_ASSET_DIRECTORY.glob("*.json")):
        try:
            raw = path.read_bytes()
            payload = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CausalChallengeDatasetError(
                f"failed to inspect chapter asset {path.name}: {error}"
            ) from error
        if isinstance(payload, Mapping) and payload.get("chapterId") == chapter_id:
            matches.append((path, raw))
    if len(matches) != 1:
        _fail(
            f"expected exactly one chapter asset file for {chapter_id}, "
            f"got {[path.name for path, _ in matches]}"
        )
    path, raw = matches[0]
    try:
        asset = load_chapter_assets(chapter_id, directory=_CHAPTER_ASSET_DIRECTORY)
    except (OSError, TypeError, ValueError) as error:
        raise CausalChallengeDatasetError(
            f"failed to load chapter asset {path.name}: {error}"
        ) from error
    return asset.chapter_asset_id, hashlib.sha256(raw).hexdigest()


def _resolve_context_sources(
    sources: tuple[CausalChallengeContextSource, ...],
) -> tuple[
    dict[str, tuple[str, str]],
    dict[str, tuple[ChapterDialogueArchive, ...]],
    dict[str, CausalChallengeRuntimePin],
]:
    identities: dict[str, tuple[str, str]] = {}
    archives: dict[str, tuple[ChapterDialogueArchive, ...]] = {}
    runtime_pins: dict[str, CausalChallengeRuntimePin] = {}
    for source, spec in zip(sources, _CONTEXT_SOURCE_SPECS, strict=True):
        expected_chapter, expected_directory, expected_dataset_id, loader = spec
        if source.chapter_id != expected_chapter or source.dataset_directory != expected_directory:
            _fail("causal challenge context source order changed after parsing")
        directory = _EVALUATION_DIRECTORY / source.dataset_directory
        try:
            snapshot = loader(directory)
        except (OSError, TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(
                f"failed to load context source {source.dataset_directory}: {error}"
            ) from error
        if snapshot.manifest.dataset_id != expected_dataset_id:
            _fail(f"context source {source.dataset_directory} dataset identity differs")
        if snapshot.manifest_hash != source.manifest_hash:
            _fail(
                f"context source {source.dataset_directory} manifestHash differs "
                "from the canonical dataset snapshot"
            )
        modular = snapshot.manifest.modular_context
        if modular is None:
            _fail(f"context source {source.dataset_directory} is not modular r5")
        identities[source.chapter_id] = (
            modular.persona_revision,
            modular.relationship_profile_revision,
        )
        archives[source.chapter_id] = modular.prior_archives
        runtime_pin = CausalChallengeRuntimePin(
            chapter_id=source.chapter_id,
            prompt_versions=_runtime_role_versions(
                modular.prompt_versions,
                path=f"context source {source.dataset_directory} promptVersions",
            ),
            model_config_versions=_runtime_role_versions(
                modular.model_config_versions,
                path=f"context source {source.dataset_directory} modelConfigVersions",
            ),
        )
        if dict(runtime_pin.prompt_versions)["ASSESSOR"] != (
            _CANONICAL_ASSESSOR_PROMPT_VERSIONS[source.chapter_id]
        ):
            _fail(
                f"context source {source.dataset_directory} must pin the canonical "
                "r5-v1 ASSESSOR prompt"
            )
        runtime_pins[source.chapter_id] = runtime_pin
    return identities, archives, runtime_pins


def _runtime_role_versions(
    values: tuple[tuple[str, str], ...],
    *,
    path: str,
) -> tuple[tuple[str, str], ...]:
    mapping = dict(values)
    if len(mapping) != len(values) or set(mapping) != set(_RUNTIME_ROLES):
        _fail(f"{path} must cover DIALOGUE/ASSESSOR/FINAL_DIALOGUE exactly")
    if any(not mapping[role].strip() for role in _RUNTIME_ROLES):
        _fail(f"{path} values must not be empty")
    return tuple((role, mapping[role]) for role in _RUNTIME_ROLES)


def _load_context_fixtures(
    fixture_name: str | None,
    *,
    directory: Path,
) -> tuple[
    tuple[CausalChallengeContextFixture, ...],
    tuple[str, bytes] | None,
]:
    if fixture_name is None:
        return (), None
    fixture_path = directory / fixture_name
    try:
        raw = fixture_path.read_bytes()
        payload = _object(json.loads(raw), "context fixture file")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CausalChallengeDatasetError(f"failed to read contextFixtureFile: {error}") from error
    _exact_fields(payload, _CONTEXT_FIXTURE_FILE_FIELDS, "context fixture file")
    schema_version = _text(payload["schemaVersion"], "context fixture file.schemaVersion")
    if schema_version != CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION:
        _fail("unsupported causal challenge context fixture schema")
    fixtures = tuple(
        _context_fixture(value, f"context fixture file.fixtures[{index}]")
        for index, value in enumerate(_list(payload["fixtures"], "context fixture file.fixtures"))
    )
    if not fixtures:
        _fail("context fixture file.fixtures must not be empty")
    fixture_ids = [fixture.fixture_id for fixture in fixtures]
    if len(fixture_ids) != len(set(fixture_ids)):
        _fail("context fixture IDs must be unique")
    return fixtures, (fixture_name, raw)


def _load_reference_assessments(
    raw: bytes,
    *,
    scenarios: list[CausalChallengeScenario],
) -> tuple[
    CausalChallengeReferenceAssessmentProvenance,
    tuple[CausalChallengeReferenceAssessment, ...],
]:
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise CausalChallengeDatasetError(
            f"reference semantic assessment file is not UTF-8: {error}"
        ) from error
    payloads: list[Mapping[str, Any]] = []
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            payloads.append(_object(json.loads(line), f"reference assessments:{line_no}"))
        except json.JSONDecodeError as error:
            raise CausalChallengeDatasetError(
                f"invalid reference semantic assessment JSON at line {line_no}: {error}"
            ) from error
    if not payloads:
        _fail("reference semantic assessment file must not be empty")
    provenance = _reference_assessment_provenance(
        payloads[0], path="reference assessments:1"
    )
    records = tuple(
        _reference_assessment_record(payload, path=f"reference assessments:{index}")
        for index, payload in enumerate(payloads[1:], start=2)
    )
    _validate_reference_assessment_coverage(records, scenarios=scenarios)
    return provenance, records


def _reference_assessment_provenance(
    payload: Mapping[str, Any], *, path: str
) -> CausalChallengeReferenceAssessmentProvenance:
    _exact_fields(payload, _REFERENCE_PROVENANCE_FIELDS, path)
    if payload["recordType"] != "PROVENANCE":
        _fail(f"{path}.recordType must be PROVENANCE")
    if payload["schemaVersion"] != CAUSAL_CHALLENGE_REFERENCE_ASSESSMENT_SCHEMA_VERSION:
        _fail("unsupported reference semantic assessment schema")
    if payload["annotationMethod"] not in {
        "MODEL_ASSISTED_DRAFT",
        "HUMAN_AUTHORED_REFERENCE_SEMANTICS",
    }:
        _fail("reference semantic assessment annotationMethod is unsupported")
    if payload["reviewStatus"] not in {"PENDING_HUMAN_REVIEW", "HUMAN_REVIEWED"}:
        _fail("reference semantic assessment reviewStatus is unsupported")
    if (
        payload["annotationMethod"] == "MODEL_ASSISTED_DRAFT"
        and payload["reviewStatus"] != "PENDING_HUMAN_REVIEW"
    ):
        _fail("model-assisted reference semantics cannot self-assert human review")
    if payload["relationshipRuleSetVersion"] != RelationshipRuleSet.bootstrap().version:
        _fail("reference semantic assessment relationship vocabulary differs from production")
    if payload["turnAssessmentSchemaVersion"] != "turn-assessment-v1":
        _fail("reference semantic assessment TurnAssessment schema differs from production")
    annotated_at = _text(payload["annotatedAt"], f"{path}.annotatedAt")
    try:
        if date.fromisoformat(annotated_at).isoformat() != annotated_at:
            _fail(f"{path}.annotatedAt must use YYYY-MM-DD")
    except ValueError as error:
        raise CausalChallengeDatasetError(
            f"{path}.annotatedAt must use YYYY-MM-DD"
        ) from error
    return CausalChallengeReferenceAssessmentProvenance(
        annotation_method=str(payload["annotationMethod"]),
        annotator_id=_neutral_id(payload["annotatorId"], f"{path}.annotatorId"),
        annotated_at=annotated_at,
        guideline_version=_neutral_id(
            payload["guidelineVersion"], f"{path}.guidelineVersion"
        ),
        review_status=str(payload["reviewStatus"]),
        relationship_rule_set_version=str(payload["relationshipRuleSetVersion"]),
        turn_assessment_schema_version=str(payload["turnAssessmentSchemaVersion"]),
    )


def _reference_assessment_record(
    payload: Mapping[str, Any], *, path: str
) -> CausalChallengeReferenceAssessment:
    _exact_fields(payload, _REFERENCE_ASSESSMENT_RECORD_FIELDS, path)
    if payload["recordType"] != "ASSESSMENT":
        _fail(f"{path}.recordType must be ASSESSMENT")
    source_digest = _text(payload["sourceDigest"], f"{path}.sourceDigest")
    if _SHA256.fullmatch(source_digest) is None:
        _fail(f"expected lowercase SHA-256 at {path}.sourceDigest")
    chapter_id = _text(payload["chapterId"], f"{path}.chapterId")
    if chapter_id not in _CONTRACT_FACTORIES:
        _fail(f"unsupported reference assessment chapterId at {path}")
    turn_no = _positive_int(payload["turnNo"], f"{path}.turnNo")
    assessment = _object(payload["assessment"], f"{path}.assessment")
    _exact_fields(assessment, _REFERENCE_ASSESSMENT_FIELDS, f"{path}.assessment")
    if assessment["flagCandidates"] != []:
        _fail("reference semantic assessment flagCandidates are unsupported without evidence")
    production_payload, blocker_evidence = _reference_production_assessment_payload(
        assessment,
        path=f"{path}.assessment",
    )
    # Source-specific evidence is validated once the digest is bound to a scenario
    # turn. This first pass still enforces every production enum, reason/axis/magnitude
    # rule, flag/blocker vocabulary and TurnAssessment cardinality.
    validator = TurnAssessmentValidator(RelationshipRuleSet.bootstrap())
    try:
        validated = validator.validate(
            production_payload,
            user_message=" ".join(impact["evidence"] for impact in assessment["impacts"])
            or "no user evidence",
            character_dialogue=" ".join(
                event["evidence"]
                for event in assessment["topicEventCandidates"]
                if event["evidenceSource"]
                == CausalChallengeAssessmentEvidenceSource.REFERENCE_RESPONSE.value
            )
            or "no reference evidence",
        )
    except ValueError as error:
        raise CausalChallengeDatasetError(
            f"reference semantic assessment production vocabulary mismatch at {path}: {error}"
        ) from error
    return CausalChallengeReferenceAssessment(
        source_digest=source_digest,
        chapter_id=chapter_id,
        turn_no=turn_no,
        assessment=validated,
        blocker_evidence=blocker_evidence,
    )


def _reference_production_assessment_payload(
    payload: Mapping[str, Any], *, path: str
) -> tuple[dict[str, object], tuple[CausalChallengeReferenceBlocker, ...]]:
    impacts: list[dict[str, object]] = []
    for index, raw in enumerate(_list(payload["impacts"], f"{path}.impacts")):
        item_path = f"{path}.impacts[{index}]"
        impact = _object(raw, item_path)
        _exact_fields(impact, _REFERENCE_IMPACT_FIELDS, item_path)
        if impact["evidenceSource"] != CausalChallengeAssessmentEvidenceSource.USER.value:
            _fail(f"{item_path}.evidenceSource must be USER for relationship impacts")
        impacts.append(
            {
                key: impact[key]
                for key in ("axis", "direction", "magnitude", "reasonCode", "evidence")
            }
        )
    blockers: list[CausalChallengeReferenceBlocker] = []
    for index, raw in enumerate(
        _list(payload["blockerCandidates"], f"{path}.blockerCandidates")
    ):
        item_path = f"{path}.blockerCandidates[{index}]"
        blocker = _object(raw, item_path)
        _exact_fields(blocker, _REFERENCE_BLOCKER_FIELDS, item_path)
        try:
            source = CausalChallengeAssessmentEvidenceSource(blocker["evidenceSource"])
        except (TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(
                f"invalid blocker evidenceSource at {item_path}"
            ) from error
        if source is not CausalChallengeAssessmentEvidenceSource.USER:
            _fail(f"{item_path}.evidenceSource must be USER")
        blockers.append(
            CausalChallengeReferenceBlocker(
                code=_text(blocker["code"], f"{item_path}.code"),
                evidence=_text_preserving_whitespace(
                    blocker["evidence"], f"{item_path}.evidence"
                ),
                evidence_source=source,
            )
        )
    blocker_codes = tuple(blocker.code for blocker in blockers)
    if len(blocker_codes) != len(set(blocker_codes)):
        _fail(f"duplicate blocker code at {path}.blockerCandidates")

    events: list[dict[str, object]] = []
    for index, raw in enumerate(
        _list(payload["topicEventCandidates"], f"{path}.topicEventCandidates")
    ):
        item_path = f"{path}.topicEventCandidates[{index}]"
        event = _object(raw, item_path)
        _exact_fields(event, _REFERENCE_TOPIC_FIELDS, item_path)
        try:
            actor = TopicActor(event["actor"])
            kind = TopicEventKind(event["kind"])
            TopicActivity(event["activity"])
            source = CausalChallengeAssessmentEvidenceSource(event["evidenceSource"])
        except (TypeError, ValueError) as error:
            raise CausalChallengeDatasetError(
                f"invalid reference topic vocabulary at {item_path}"
            ) from error
        expected_source = (
            CausalChallengeAssessmentEvidenceSource.USER
            if actor is TopicActor.USER and kind is TopicEventKind.OPTION_SELECTED
            else CausalChallengeAssessmentEvidenceSource.REFERENCE_RESPONSE
        )
        if source is not expected_source:
            _fail(
                f"{item_path}.evidenceSource differs from actor/kind source ownership"
            )
        events.append(
            {
                key: event[key]
                for key in ("activity", "kind", "actor", "evidence", "candidateId")
            }
        )
    return (
        {
            "schemaVersion": payload["schemaVersion"],
            "impacts": impacts,
            "flagCandidates": payload["flagCandidates"],
            "blockerCandidates": list(blocker_codes),
            "topicEventCandidates": events,
            "meaningful": payload["meaningful"],
        },
        tuple(blockers),
    )


def _validate_reference_assessment_coverage(
    records: tuple[CausalChallengeReferenceAssessment, ...],
    *,
    scenarios: list[CausalChallengeScenario],
) -> None:
    expected: dict[str, list[tuple[CausalChallengeScenario, int]]] = defaultdict(list)
    for scenario in scenarios:
        for turn in scenario.turns[:-1]:
            expected[reference_assessment_source_digest(scenario, turn_no=turn.turn_no)].append(
                (scenario, turn.turn_no)
            )
    actual = {record.source_digest: record for record in records}
    if len(actual) != len(records):
        _fail("reference semantic assessment sourceDigest values must be unique")
    missing = sorted(set(expected) - set(actual))
    unexpected = sorted(set(actual) - set(expected))
    if missing or unexpected:
        _fail(
            "reference semantic assessments must exactly cover every distinct "
            f"preterminal source history; missing={missing}, unexpected={unexpected}"
        )
    rules = RelationshipRuleSet.bootstrap()
    validator = TurnAssessmentValidator(rules)
    for digest, sources in expected.items():
        record = actual[digest]
        for scenario, turn_no in sources:
            if record.chapter_id != scenario.chapter_id or record.turn_no != turn_no:
                _fail(
                    "reference semantic assessment chapter/turn differs from source digest"
                )
            turn = scenario.turns[turn_no - 1]
            contract = turn.response_contract
            if contract is None:
                _fail(f"scenario {scenario.scenario_id} turn {turn_no} has no responseContract")
            for blocker in record.blocker_evidence:
                if blocker.evidence not in turn.user_message:
                    _fail(
                        "reference semantic assessment blocker evidence must be an exact "
                        f"substring of the user message at {scenario.chapter_id} turn {turn_no}"
                    )
            if frozenset(blocker.code for blocker in record.blocker_evidence) != (
                record.assessment.blocker_candidates
            ):
                _fail("reference blocker evidence coverage differs from blockerCandidates")
            raw_record = _record_payload_for_validation(record)
            try:
                rebound = validator.validate(
                    raw_record,
                    user_message=turn.user_message,
                    character_dialogue=contract.reference_message,
                )
            except ValueError as error:
                raise CausalChallengeDatasetError(
                    "reference semantic assessment evidence/production vocabulary "
                    f"mismatch at {scenario.chapter_id} turn {turn_no}: {error}"
                ) from error
            if rebound != record.assessment:
                _fail("reference semantic assessment changed after source evidence binding")
            _validate_reference_topic_marker(
                scenario=scenario,
                turn_no=turn_no,
                assessment=record.assessment,
            )


def _record_payload_for_validation(
    record: CausalChallengeReferenceAssessment,
) -> dict[str, object]:
    assessment = record.assessment
    return {
        "schemaVersion": assessment.schema_version,
        "impacts": [
            {
                "axis": impact.axis.value,
                "direction": impact.direction.value,
                "magnitude": impact.magnitude.value,
                "reasonCode": impact.reason_code,
                "evidence": impact.evidence,
            }
            for impact in assessment.impacts
        ],
        "flagCandidates": sorted(assessment.flag_candidates),
        "blockerCandidates": sorted(assessment.blocker_candidates),
        "topicEventCandidates": [
            {
                "activity": event.activity.value,
                "kind": event.kind.value,
                "actor": event.actor.value,
                "evidence": event.evidence,
                "candidateId": event.candidate_id,
            }
            for event in assessment.topic_event_candidates
        ],
        "meaningful": assessment.meaningful,
    }


def _validate_reference_topic_marker(
    *,
    scenario: CausalChallengeScenario,
    turn_no: int,
    assessment: TurnAssessment,
) -> None:
    turn = scenario.turns[turn_no - 1]
    contract = turn.response_contract
    assert contract is not None
    marker = _PREREQUISITE_MEANING_MARKERS[scenario.chapter_id]
    marker_required = marker in {
        (meaning.meaning_id, meaning.description) for meaning in contract.required_meanings
    }
    chapter_contract = _contract_for(scenario.chapter_id, "reference assessment")
    expected_kind = chapter_contract.gate_table.prerequisite_kind
    events = tuple(
        event
        for event in assessment.topic_event_candidates
        if event.actor is TopicActor.CHARACTER and event.kind is expected_kind
    )
    if marker_required != (len(events) == 1):
        _fail(
            "reference semantic assessment prerequisite topic event must correspond "
            "exactly to the authored requiredMeaning marker"
        )


def _reference_settlement(snapshot, scenario):
    rules = RelationshipRuleSet.bootstrap()
    if snapshot.manifest.relationship_rule_set_version != rules.version:
        _fail("reference settlement replay rules differ from the dataset pin")
    contract = _contract_for(scenario.chapter_id, "reference settlement replay")
    runtime = ChapterRuntime(relationship_rules=rules)
    chapter = runtime.start(
        f"reference-oracle-{scenario.scenario_id}",
        initial_state=scenario.initial_state,
        contract=contract,
        assets=load_chapter_assets(
            scenario.chapter_id,
            directory=_CHAPTER_ASSET_DIRECTORY,
        ),
    )
    for turn in scenario.turns[:-1]:
        response_contract = turn.response_contract
        if response_contract is None:
            _fail(f"scenario {scenario.scenario_id} preterminal turn has no response contract")
        chapter = runtime.commit_dialogue(
            chapter,
            user_message=turn.user_message,
            character_dialogue=response_contract.reference_message,
        )
        chapter = runtime.submit_assessment(
            chapter,
            turn_no=turn.turn_no,
            assessment=snapshot.reference_assessment_for(scenario, turn_no=turn.turn_no),
        )
    terminal = scenario.turns[-1]
    chapter = runtime.begin_final_proposal(
        chapter,
        user_message=terminal.user_message,
        evidence=terminal.user_message,
    )
    chapter = runtime.settle(chapter)
    settlement = chapter.settlement
    if settlement is None:
        _fail(f"scenario {scenario.scenario_id} reference settlement is missing")
    return settlement


def _project_removed_phase_oracles(
    snapshot: CausalChallengeDatasetSnapshot,
) -> CausalChallengeDatasetSnapshot:
    scenarios = []
    for scenario in snapshot.scenarios:
        if scenario.expectation.expected_settlement_reason_codes != ("FAIL_BEFORE_SHOW",):
            scenarios.append(scenario)
            continue
        settlement = _reference_settlement(snapshot, scenario)
        terminal = scenario.turns[-1]
        response_contract = terminal.response_contract
        if response_contract is None:
            _fail(f"scenario {scenario.scenario_id} terminal response contract is missing")
        scenarios.append(
            replace(
                scenario,
                turns=(
                    *scenario.turns[:-1],
                    replace(
                        terminal,
                        response_contract=replace(
                            response_contract,
                            required_character_act=settlement.required_character_act,
                        ),
                    ),
                ),
                expectation=replace(
                    scenario.expectation,
                    outcome=settlement.outcome,
                    expected_character_act=settlement.required_character_act,
                    expected_settlement_reason_codes=settlement.reason_codes,
                ),
            )
        )
    return replace(snapshot, scenarios=tuple(scenarios))


def validate_reference_settlement_oracles(
    snapshot: CausalChallengeDatasetSnapshot,
) -> None:
    """Replay independent semantic annotations, then compare only the final oracle."""

    for scenario in snapshot.scenarios:
        settlement = _reference_settlement(snapshot, scenario)
        actual = (
            settlement.outcome,
            settlement.required_character_act,
            settlement.reason_codes,
        )
        expected = (
            scenario.expectation.outcome,
            scenario.expectation.expected_character_act,
            scenario.expectation.expected_settlement_reason_codes,
        )
        if actual != expected:
            _fail(
                f"scenario {scenario.scenario_id} expectation contradicts independent "
                f"reference semantic replay: expected={expected!r}, actual={actual!r}"
            )


def _context_fixture(value: object, path: str) -> CausalChallengeContextFixture:
    payload = _object(value, path)
    _exact_fields(payload, _CONTEXT_FIXTURE_FIELDS, path)
    fixture = CausalChallengeContextFixture(
        fixture_id=_neutral_id(payload["fixtureId"], f"{path}.fixtureId"),
        archives=tuple(
            _archive(archive, f"{path}.archives[{index}]")
            for index, archive in enumerate(_list(payload["archives"], f"{path}.archives"))
        ),
    )
    _validate_fixture_progression(fixture)
    return fixture


def _archive(value: object, path: str) -> ChapterDialogueArchive:
    payload = _object(value, path)
    _exact_fields(payload, _ARCHIVE_FIELDS, path)
    messages: list[ChatMessage] = []
    for index, raw_message in enumerate(_list(payload["messages"], f"{path}.messages")):
        message_path = f"{path}.messages[{index}]"
        message = _object(raw_message, message_path)
        _exact_fields(message, _MESSAGE_FIELDS, message_path)
        try:
            messages.append(
                ChatMessage(
                    role=ChatRole(_text(message["role"], f"{message_path}.role")),
                    content=_text_preserving_whitespace(
                        message["content"], f"{message_path}.content"
                    ),
                )
            )
        except ValueError as error:
            raise CausalChallengeDatasetError(
                f"invalid context fixture message at {message_path}: {error}"
            ) from error
    try:
        return EvaluationChapterDialogueArchive(
            schema_version=_text(payload["schemaVersion"], f"{path}.schemaVersion"),
            quest_session_id=_text(payload["questSessionId"], f"{path}.questSessionId"),
            run_id=_text(payload["runId"], f"{path}.runId"),
            chapter_uid=evaluation_chapter_uid(
                _text(payload["chapterId"], f"{path}.chapterId")
            ),
            resulting_stage=Stage(_text(payload["resultingStage"], f"{path}.resultingStage")),
            messages=tuple(messages),
        )
    except (ChapterTranscriptViolation, ValueError) as error:
        raise CausalChallengeDatasetError(
            f"invalid context fixture archive at {path}: {error}"
        ) from error


def _validate_fixture_progression(fixture: CausalChallengeContextFixture) -> None:
    archive_ids = tuple(evaluation_chapter_key(archive.chapter_uid) for archive in fixture.archives)
    valid_progressions = (
        (),
        ("FIRST_MEETING_CAFE",),
        ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"),
    )
    if archive_ids not in valid_progressions:
        _fail(
            f"context fixture {fixture.fixture_id} archives are not an ordered "
            "successful chapter prefix"
        )
    if fixture.archives:
        session_id = fixture.archives[0].quest_session_id
        if any(archive.quest_session_id != session_id for archive in fixture.archives):
            _fail(f"context fixture {fixture.fixture_id} archives must share questSessionId")
    for archive in fixture.archives:
        chapter_key = evaluation_chapter_key(archive.chapter_uid)
        expected_stage = _ARCHIVE_RESULTING_STAGES[chapter_key]
        if archive.resulting_stage is not expected_stage:
            _fail(
                f"context fixture {fixture.fixture_id} archive {chapter_key} "
                "resultingStage differs from its chapter target"
            )


def _validate_fixture_for_scenario(
    fixture: CausalChallengeContextFixture,
    *,
    scenario: CausalChallengeScenario,
) -> None:
    try:
        expected_ids = required_predecessor_chapter_ids(scenario.chapter_id)
    except ChapterTranscriptViolation as error:
        raise CausalChallengeDatasetError(str(error)) from error
    archive_ids = tuple(evaluation_chapter_key(archive.chapter_uid) for archive in fixture.archives)
    if archive_ids != expected_ids:
        _fail(
            f"scenario {scenario.scenario_id} context fixture {fixture.fixture_id} "
            f"must contain predecessor chapters {list(expected_ids)}"
        )


def _safe_scenario_path(filename: str, *, directory: Path, path: str) -> Path:
    relative = Path(filename)
    if (
        relative.is_absolute()
        or len(relative.parts) != 1
        or relative.name != filename
        or relative.suffix != ".jsonl"
        or "\\" in filename
    ):
        _fail(f"{path} must be a simple relative .jsonl filename")
    base = directory.resolve()
    resolved = (directory / relative).resolve()
    if not resolved.is_relative_to(base):
        _fail(f"{path} escapes the dataset directory")
    return resolved


def _optional_simple_json_filename(value: object, path: str) -> str | None:
    if value is None:
        return None
    filename = _text(value, path)
    relative = Path(filename)
    if (
        relative.is_absolute()
        or len(relative.parts) != 1
        or relative.name != filename
        or relative.suffix != ".json"
        or "\\" in filename
    ):
        _fail(f"{path} must be null or a simple relative .json filename")
    return filename


def _required_simple_jsonl_filename(value: object, path: str) -> str:
    filename = _text(value, path)
    relative = Path(filename)
    if (
        relative.is_absolute()
        or len(relative.parts) != 1
        or relative.name != filename
        or relative.suffix != ".jsonl"
        or "\\" in filename
    ):
        _fail(f"{path} must be a simple relative .jsonl filename")
    return filename


def _manifest_hash(inputs: list[tuple[str, bytes]]) -> str:
    digest = hashlib.sha256()
    for name, raw in sorted(inputs):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw)
        digest.update(b"\0")
    return digest.hexdigest()


def _neutral_id(value: object, path: str) -> str:
    text = _text(value, path)
    if _OUTCOME_TOKEN.search(text):
        _fail(f"outcome label token is forbidden at {path}")
    return text


def _optional_neutral_id(value: object, path: str) -> str | None:
    return None if value is None else _neutral_id(value, path)


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        _fail(f"expected array at {path}")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"expected non-empty text at {path}")
    return value.strip()


def _text_preserving_whitespace(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"expected non-empty text at {path}")
    return value


def _non_empty_text_tuple(value: object, path: str) -> tuple[str, ...]:
    values = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path)))
    if not values:
        _fail(f"{path} must not be empty")
    if len(values) != len(set(values)):
        _fail(f"duplicate text at {path}")
    return values


def _non_empty_unique_positive_int_tuple(value: object, path: str) -> tuple[int, ...]:
    values = tuple(
        _positive_int(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path))
    )
    if not values:
        _fail(f"{path} must not be empty")
    if len(values) != len(set(values)):
        _fail(f"duplicate turn number at {path}")
    return values


def _integer(value: object, path: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        _fail(f"expected integer at {path}")
    return value


def _positive_int(value: object, path: str) -> int:
    result = _integer(value, path)
    if result <= 0:
        _fail(f"expected positive integer at {path}")
    return result


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        _fail(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _fail(message: str) -> NoReturn:
    raise CausalChallengeDatasetError(message)


__all__ = [
    "CAUSAL_CHALLENGE_DATASET_ID",
    "CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION",
    "CAUSAL_CHALLENGE_REFERENCE_ASSESSMENT_SCHEMA_VERSION",
    "CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION",
    "CAUSAL_CHALLENGE_STATUS",
    "CAUSAL_CHALLENGE_SUITE_KIND",
    "CAUSAL_CHALLENGE_VARIANT_IDS",
    "CAUSAL_CHALLENGE_VERSION",
    "PERSONA_IDENTITY_CAUSAL_VARIABLE",
    "MEMORY_CONTEXT_RECENCY_CAUSAL_VARIABLE",
    "TERMINAL_REQUEST_SURFACE_CAUSAL_VARIABLE",
    "CausalChallengeDatasetError",
    "CausalChallengeDatasetLoader",
    "load_causal_challenge",
    "validate_reference_settlement_oracles",
]

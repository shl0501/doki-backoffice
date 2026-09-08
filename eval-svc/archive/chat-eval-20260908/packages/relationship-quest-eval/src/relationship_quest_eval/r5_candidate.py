from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
    R5_SOME_DATE_FINAL_PROMPT_VERSION,
)

from relationship_quest_eval.cross_chapter_journey import (
    CrossChapterJourneySnapshot,
)
from relationship_quest_eval.legacy.split_compiler import (
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_PROMPT_VERSION,
    FINAL_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
)
from relationship_quest_eval.local_prompt_blueprint import (
    build_missing_local_prompt_blueprints,
)
from relationship_quest_eval.observability.langfuse_first_date_prompt import (
    build_repository_first_date_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    SplitPromptKind,
    build_repository_split_prompt_definitions,
)

EXPERIMENT_ARM_SCHEMA_VERSION = "persona-cross-chapter-experiment-arms-v1"
_MANIFEST_ID = "persona-r5-cross-chapter-candidate"
_CANDIDATE_ID = "han-seoyun-persona-r5-carryover-v1"
_PLANNED_LANGFUSE_LABEL = "persona-r5-evaluation-candidate"
_CHAPTER_IDS = (
    "FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG",
)
_PROMPT_KINDS = (
    SplitPromptKind.DIALOGUE,
    SplitPromptKind.ASSESSOR,
    SplitPromptKind.FINAL_DIALOGUE,
)
_CONTRACTS = {
    contract.chapter_key: contract
    for contract in (
        first_meeting_contract(),
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
    )
}

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "manifestId",
        "version",
        "status",
        "candidateId",
        "baseline",
        "candidate",
        "plannedLangfuseLabel",
        "remotePromptVersions",
        "remoteDatasetRunId",
        "createdAt",
    }
)
_ARM_FIELDS = frozenset(
    {
        "arm",
        "journeyDataset",
        "personaRevision",
        "personaDigest",
        "chapterAssetDigests",
        "relationshipProfiles",
        "promptDefinitions",
        "modelConfigs",
        "transcriptPolicyVersion",
    }
)
_JOURNEY_FIELDS = frozenset({"datasetId", "version", "manifestHash"})
_ASSET_FIELDS = frozenset({"chapterId", "digest"})
_PROFILE_FIELDS = frozenset({"chapterId", "revision", "digest"})
_MODEL_FIELDS = frozenset({"promptKind", "version", "digest"})
_PROMPT_FIELDS = frozenset(
    {
        "chapterId",
        "promptKind",
        "name",
        "promptVersion",
        "templateDigest",
        "bindingMode",
        "modelConfigVersion",
    }
)


class ExperimentArmManifestError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class JourneyDatasetPin:
    dataset_id: str
    version: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class ChapterAssetPin:
    chapter_id: str
    digest: str


@dataclass(frozen=True, slots=True)
class RelationshipProfilePin:
    chapter_id: str
    revision: str
    digest: str


@dataclass(frozen=True, slots=True)
class ModelConfigPin:
    prompt_kind: SplitPromptKind
    version: str
    digest: str


@dataclass(frozen=True, slots=True)
class ArmPromptDefinitionPin:
    chapter_id: str
    prompt_kind: SplitPromptKind
    name: str
    prompt_version: str
    template_digest: str
    binding_mode: str
    model_config_version: str


@dataclass(frozen=True, slots=True)
class ExperimentArm:
    arm: str
    journey_dataset: JourneyDatasetPin
    persona_revision: str
    persona_digest: str
    chapter_asset_digests: tuple[ChapterAssetPin, ...]
    relationship_profiles: tuple[RelationshipProfilePin, ...]
    prompt_definitions: tuple[ArmPromptDefinitionPin, ...]
    model_configs: tuple[ModelConfigPin, ...]
    transcript_policy_version: str


@dataclass(frozen=True, slots=True)
class ExperimentArmSnapshot:
    schema_version: str
    manifest_id: str
    version: str
    status: str
    candidate_id: str
    baseline: ExperimentArm
    candidate: ExperimentArm
    planned_langfuse_label: str
    remote_prompt_versions: tuple[int, ...]
    remote_dataset_run_id: str | None
    created_at: str
    manifest_hash: str


def load_r5_experiment_arms(
    directory: Path,
    *,
    project_root: Path,
    journey_snapshot: CrossChapterJourneySnapshot,
) -> ExperimentArmSnapshot:
    path = directory / "manifest.json"
    try:
        raw = path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ExperimentArmManifestError("unable to read experiment arm manifest") from error
    root = _object(payload, "manifest")
    _exact_fields(root, _ROOT_FIELDS, "manifest")
    schema = _text(root["schemaVersion"], "manifest.schemaVersion")
    if schema != EXPERIMENT_ARM_SCHEMA_VERSION:
        _fail(f"unsupported experiment arm schema: {schema}")
    manifest_id = _text(root["manifestId"], "manifest.manifestId")
    version = _text(root["version"], "manifest.version")
    if manifest_id != _MANIFEST_ID or directory.name != f"{manifest_id}-v{version}":
        _fail("experiment arm directory identity differs from manifest")
    status = _text(root["status"], "manifest.status")
    if status != "DRAFT_EVALUATION_CANDIDATE":
        _fail("experiment arm status must be DRAFT_EVALUATION_CANDIDATE")

    baseline = _arm(root["baseline"], "manifest.baseline", expected_arm="baseline")
    candidate = _arm(root["candidate"], "manifest.candidate", expected_arm="candidate")
    if baseline.journey_dataset != candidate.journey_dataset:
        _fail("baseline and candidate must use the same journey dataset")
    if baseline.model_configs != candidate.model_configs:
        _fail("baseline and candidate must use the same model configs")
    _validate_journey_pin(baseline.journey_dataset, journey_snapshot)
    _validate_local_pins(
        baseline,
        project_root=project_root,
        expect_r5=False,
    )
    _validate_local_pins(
        candidate,
        project_root=project_root,
        expect_r5=True,
    )
    _validate_prompt_symmetry(baseline, candidate, project_root=project_root)

    candidate_id = _text(root["candidateId"], "manifest.candidateId")
    if candidate_id != _CANDIDATE_ID:
        _fail("candidate identity differs from the local experiment contract")
    label = _text(root["plannedLangfuseLabel"], "manifest.plannedLangfuseLabel")
    if label != _PLANNED_LANGFUSE_LABEL:
        _fail("planned Langfuse label differs from the local candidate label")
    remote_versions = root["remotePromptVersions"]
    if remote_versions != []:
        _fail("remote prompt versions must remain empty before Phase 3 sync")
    if root["remoteDatasetRunId"] is not None:
        _fail("remote DatasetRun id must remain null before Phase 3 execution")

    return ExperimentArmSnapshot(
        schema_version=schema,
        manifest_id=manifest_id,
        version=version,
        status=status,
        candidate_id=candidate_id,
        baseline=baseline,
        candidate=candidate,
        planned_langfuse_label=label,
        remote_prompt_versions=(),
        remote_dataset_run_id=None,
        created_at=_text(root["createdAt"], "manifest.createdAt"),
        manifest_hash=hashlib.sha256(raw).hexdigest(),
    )


def _arm(value: object, path: str, *, expected_arm: str) -> ExperimentArm:
    payload = _object(value, path)
    _exact_fields(payload, _ARM_FIELDS, path)
    arm = _text(payload["arm"], f"{path}.arm")
    if arm != expected_arm:
        _fail(f"arm identity differs at {path}")
    assets = tuple(
        _asset_pin(item, f"{path}.chapterAssetDigests[{index}]")
        for index, item in enumerate(
            _list(payload["chapterAssetDigests"], f"{path}.chapterAssetDigests")
        )
    )
    profiles = tuple(
        _profile_pin(item, f"{path}.relationshipProfiles[{index}]")
        for index, item in enumerate(
            _list(payload["relationshipProfiles"], f"{path}.relationshipProfiles")
        )
    )
    prompts = tuple(
        _prompt_pin(item, f"{path}.promptDefinitions[{index}]")
        for index, item in enumerate(
            _list(payload["promptDefinitions"], f"{path}.promptDefinitions")
        )
    )
    model_configs = tuple(
        _model_pin(item, f"{path}.modelConfigs[{index}]")
        for index, item in enumerate(_list(payload["modelConfigs"], f"{path}.modelConfigs"))
    )
    _require_ordered_chapter_coverage(assets, path=f"{path}.chapterAssetDigests")
    expected_prompt_keys = tuple(
        (chapter_id, kind) for chapter_id in _CHAPTER_IDS for kind in _PROMPT_KINDS
    )
    actual_prompt_keys = tuple((prompt.chapter_id, prompt.prompt_kind) for prompt in prompts)
    if actual_prompt_keys != expected_prompt_keys:
        _fail(f"prompt definition coverage differs at {path}")
    if tuple(pin.prompt_kind for pin in model_configs) != _PROMPT_KINDS:
        _fail(f"model config coverage differs at {path}")
    if len({prompt.name for prompt in prompts}) != len(prompts):
        _fail(f"prompt names must be unique at {path}")
    model_by_kind = {pin.prompt_kind: pin for pin in model_configs}
    for prompt in prompts:
        if prompt.model_config_version != model_by_kind[prompt.prompt_kind].version:
            _fail(f"prompt model config differs from arm pin at {path}")
    return ExperimentArm(
        arm=arm,
        journey_dataset=_journey_pin(payload["journeyDataset"], f"{path}.journeyDataset"),
        persona_revision=_text(payload["personaRevision"], f"{path}.personaRevision"),
        persona_digest=_digest(payload["personaDigest"], f"{path}.personaDigest"),
        chapter_asset_digests=assets,
        relationship_profiles=profiles,
        prompt_definitions=prompts,
        model_configs=model_configs,
        transcript_policy_version=_text(
            payload["transcriptPolicyVersion"], f"{path}.transcriptPolicyVersion"
        ),
    )


def _journey_pin(value: object, path: str) -> JourneyDatasetPin:
    payload = _object(value, path)
    _exact_fields(payload, _JOURNEY_FIELDS, path)
    return JourneyDatasetPin(
        dataset_id=_text(payload["datasetId"], f"{path}.datasetId"),
        version=_text(payload["version"], f"{path}.version"),
        manifest_hash=_digest(payload["manifestHash"], f"{path}.manifestHash"),
    )


def _asset_pin(value: object, path: str) -> ChapterAssetPin:
    payload = _object(value, path)
    _exact_fields(payload, _ASSET_FIELDS, path)
    return ChapterAssetPin(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        digest=_digest(payload["digest"], f"{path}.digest"),
    )


def _profile_pin(value: object, path: str) -> RelationshipProfilePin:
    payload = _object(value, path)
    _exact_fields(payload, _PROFILE_FIELDS, path)
    return RelationshipProfilePin(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        revision=_text(payload["revision"], f"{path}.revision"),
        digest=_digest(payload["digest"], f"{path}.digest"),
    )


def _model_pin(value: object, path: str) -> ModelConfigPin:
    payload = _object(value, path)
    _exact_fields(payload, _MODEL_FIELDS, path)
    try:
        kind = SplitPromptKind(payload["promptKind"])
    except ValueError as error:
        raise ExperimentArmManifestError(f"invalid prompt kind at {path}") from error
    return ModelConfigPin(
        prompt_kind=kind,
        version=_text(payload["version"], f"{path}.version"),
        digest=_digest(payload["digest"], f"{path}.digest"),
    )


def _prompt_pin(value: object, path: str) -> ArmPromptDefinitionPin:
    payload = _object(value, path)
    _exact_fields(payload, _PROMPT_FIELDS, path)
    try:
        kind = SplitPromptKind(payload["promptKind"])
    except ValueError as error:
        raise ExperimentArmManifestError(f"invalid prompt kind at {path}") from error
    return ArmPromptDefinitionPin(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        prompt_kind=kind,
        name=_text(payload["name"], f"{path}.name"),
        prompt_version=_text(payload["promptVersion"], f"{path}.promptVersion"),
        template_digest=_digest(payload["templateDigest"], f"{path}.templateDigest"),
        binding_mode=_text(payload["bindingMode"], f"{path}.bindingMode"),
        model_config_version=_text(payload["modelConfigVersion"], f"{path}.modelConfigVersion"),
    )


def _validate_journey_pin(pin: JourneyDatasetPin, snapshot: CrossChapterJourneySnapshot) -> None:
    expected = JourneyDatasetPin(
        dataset_id=snapshot.manifest.dataset_id,
        version=snapshot.manifest.version,
        manifest_hash=snapshot.manifest_hash,
    )
    if pin != expected:
        _fail("experiment arm journey dataset drift")


def _validate_local_pins(
    arm: ExperimentArm,
    *,
    project_root: Path,
    expect_r5: bool,
) -> None:
    try:
        persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
            arm.persona_revision
        )
    except (OSError, ValueError) as error:
        raise ExperimentArmManifestError("unable to resolve arm persona") from error
    if persona.source_digest != arm.persona_digest:
        _fail(f"{arm.arm} persona digest drift")
    if isinstance(persona, PersonaSpecV5) is not expect_r5:
        _fail(f"{arm.arm} persona schema differs from arm kind")

    chapter_directory = project_root / "data" / "chapters"
    actual_assets: list[ChapterAssetPin] = []
    for chapter_id in _CHAPTER_IDS:
        matches = []
        for path in sorted(chapter_directory.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and payload.get("chapterId") == chapter_id:
                matches.append(path)
        if len(matches) != 1:
            _fail(f"chapter asset resolution differs for {chapter_id}")
        actual_assets.append(
            ChapterAssetPin(
                chapter_id=chapter_id,
                digest=hashlib.sha256(matches[0].read_bytes()).hexdigest(),
            )
        )
    if tuple(actual_assets) != arm.chapter_asset_digests:
        _fail(f"{arm.arm} chapter asset digest drift")

    if expect_r5:
        if tuple(pin.chapter_id for pin in arm.relationship_profiles) != _CHAPTER_IDS:
            _fail("candidate relationship profile coverage differs")
        registry = LocalRelationshipProfileRegistry(project_root / "data" / "relationship_profiles")
        for pin in arm.relationship_profiles:
            try:
                profile = registry.resolve(pin.revision)
                profile.validate_for(
                    persona=persona,
                    contract=_CONTRACTS[pin.chapter_id],
                )
            except (OSError, ValueError) as error:
                raise ExperimentArmManifestError(
                    f"candidate relationship profile drift for {pin.chapter_id}"
                ) from error
            if profile.chapter_key != pin.chapter_id or profile.source_digest != pin.digest:
                _fail(f"candidate relationship profile digest drift for {pin.chapter_id}")
        if arm.transcript_policy_version != "successful-chapter-transcript-v1":
            _fail("candidate transcript policy differs")
    else:
        if arm.relationship_profiles:
            _fail("baseline must not pin r5 relationship profiles")
        if arm.transcript_policy_version != "legacy-relationship-canon-v1":
            _fail("baseline transcript policy differs")

    registry = LocalModelConfigRegistry(project_root / "data" / "models")
    for pin in arm.model_configs:
        try:
            config = registry.resolve(pin.version)
        except (OSError, ValueError) as error:
            raise ExperimentArmManifestError("model config resolution failed") from error
        if config.source_digest != pin.digest:
            _fail(f"model config digest drift for {pin.prompt_kind.value}")


def _validate_prompt_symmetry(
    baseline: ExperimentArm,
    candidate: ExperimentArm,
    *,
    project_root: Path,
) -> None:
    if {pin.name for pin in baseline.prompt_definitions} & {
        pin.name for pin in candidate.prompt_definitions
    }:
        _fail("baseline and candidate prompt names must not overlap")
    baseline_by_key = {
        (pin.chapter_id, pin.prompt_kind): pin for pin in baseline.prompt_definitions
    }
    candidate_by_key = {
        (pin.chapter_id, pin.prompt_kind): pin for pin in candidate.prompt_definitions
    }
    expected_baseline_versions = {
        ("FIRST_MEETING_CAFE", SplitPromptKind.DIALOGUE): DIALOGUE_PROMPT_VERSION,
        ("FIRST_MEETING_CAFE", SplitPromptKind.ASSESSOR): (DEFAULT_ASSESSOR_PROMPT_VERSION),
        ("FIRST_MEETING_CAFE", SplitPromptKind.FINAL_DIALOGUE): FINAL_DIALOGUE_PROMPT_VERSION,
        ("FIRST_DATE_MUSICAL", SplitPromptKind.DIALOGUE): (FIRST_DATE_DIALOGUE_PROMPT_VERSION),
        (
            "FIRST_DATE_MUSICAL",
            SplitPromptKind.ASSESSOR,
        ): DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        (
            "FIRST_DATE_MUSICAL",
            SplitPromptKind.FINAL_DIALOGUE,
        ): FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
        ("SOME_DATE_YAJANG", SplitPromptKind.DIALOGUE): (SOME_DATE_DIALOGUE_PROMPT_VERSION),
        ("SOME_DATE_YAJANG", SplitPromptKind.ASSESSOR): (SOME_DATE_ASSESSOR_PROMPT_VERSION),
        (
            "SOME_DATE_YAJANG",
            SplitPromptKind.FINAL_DIALOGUE,
        ): SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    }
    expected_candidate_versions = {
        ("FIRST_MEETING_CAFE", SplitPromptKind.DIALOGUE): (
            R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION
        ),
        ("FIRST_MEETING_CAFE", SplitPromptKind.ASSESSOR): (
            R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION
        ),
        (
            "FIRST_MEETING_CAFE",
            SplitPromptKind.FINAL_DIALOGUE,
        ): R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
        ("FIRST_DATE_MUSICAL", SplitPromptKind.DIALOGUE): (R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION),
        ("FIRST_DATE_MUSICAL", SplitPromptKind.ASSESSOR): (R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION),
        ("FIRST_DATE_MUSICAL", SplitPromptKind.FINAL_DIALOGUE): (
            R5_FIRST_DATE_FINAL_PROMPT_VERSION
        ),
        ("SOME_DATE_YAJANG", SplitPromptKind.DIALOGUE): (R5_SOME_DATE_DIALOGUE_PROMPT_VERSION),
        ("SOME_DATE_YAJANG", SplitPromptKind.ASSESSOR): (R5_SOME_DATE_ASSESSOR_PROMPT_VERSION),
        ("SOME_DATE_YAJANG", SplitPromptKind.FINAL_DIALOGUE): (R5_SOME_DATE_FINAL_PROMPT_VERSION),
    }
    for key, version in expected_baseline_versions.items():
        if baseline_by_key[key].prompt_version != version:
            _fail(f"baseline prompt version drift for {key}")
    for key, version in expected_candidate_versions.items():
        if candidate_by_key[key].prompt_version != version:
            _fail(f"candidate prompt version drift for {key}")
    if any(pin.binding_mode != "managed-r5-candidate-v1" for pin in candidate.prompt_definitions):
        _fail("candidate prompt binding mode differs")
    ch3_baseline = [
        pin for pin in baseline.prompt_definitions if pin.chapter_id == "SOME_DATE_YAJANG"
    ]
    existing_baseline = [
        pin for pin in baseline.prompt_definitions if pin.chapter_id != "SOME_DATE_YAJANG"
    ]
    if any(pin.binding_mode != "existing-managed-r4-v1" for pin in existing_baseline):
        _fail("baseline Ch1/Ch2 binding mode differs")
    if any(pin.binding_mode != "managed-r4-ch3-mirror-v1" for pin in ch3_baseline):
        _fail("baseline Ch3 binding mode differs")

    # Existing Ch1/Ch2 definitions and the Task-1 pure local blueprints together bind
    # all 18 manifest pins to exact repository-owned template preimages. The blueprint
    # builder imports no Langfuse client and performs no sync; Task 3 adds only the
    # managed binding/config layer around these immutable bytes.
    existing = (
        *build_repository_split_prompt_definitions(project_root=project_root),
        *build_repository_first_date_prompt_definitions(project_root=project_root),
    )
    existing_by_key = {
        (
            "FIRST_MEETING_CAFE"
            if definition.name.startswith("relationship-quest/first-meeting-")
            else "FIRST_DATE_MUSICAL",
            definition.kind,
        ): definition
        for definition in existing
    }
    for key, definition in existing_by_key.items():
        pin = baseline_by_key[key]
        if (
            pin.name != definition.name
            or pin.prompt_version != definition.prompt_version
            or pin.template_digest != definition.template_digest
        ):
            _fail(f"existing r4 managed definition drift for {key}")

    for blueprint in build_missing_local_prompt_blueprints(
        project_root,
        quest_revision="han-seoyun-quest-v6",
    ):
        pins = baseline_by_key if blueprint.key.arm == "baseline" else candidate_by_key
        key = (blueprint.key.chapter_id, blueprint.key.prompt_kind)
        pin = pins[key]
        # Historical Golden pins keep generated r5-v1 writer names
        # (`data/evaluation/**` is immutable). After Task 9 the product
        # compiler stamps published split_prompt_bundle versions, so
        # candidate promptVersion/templateDigest are load-only here.
        # See docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md.
        if blueprint.key.arm == "candidate":
            if (
                pin.name != blueprint.name
                or pin.model_config_version != blueprint.model_config_version
            ):
                _fail(f"local prompt blueprint drift for {blueprint.key}")
            continue
        if (
            pin.name != blueprint.name
            or pin.prompt_version != blueprint.prompt_version
            or pin.model_config_version != blueprint.model_config_version
            or pin.template_digest != blueprint.template_digest
        ):
            _fail(f"local prompt blueprint drift for {blueprint.key}")


def _require_ordered_chapter_coverage(values: tuple[ChapterAssetPin, ...], *, path: str) -> None:
    if tuple(value.chapter_id for value in values) != _CHAPTER_IDS:
        _fail(f"chapter coverage differs at {path}")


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


def _digest(value: object, path: str) -> str:
    result = _text(value, path)
    if len(result) != 64 or any(character not in "0123456789abcdef" for character in result):
        _fail(f"expected lowercase SHA-256 digest at {path}")
    return result


def _fail(message: str) -> NoReturn:
    raise ExperimentArmManifestError(message)


__all__ = [
    "EXPERIMENT_ARM_SCHEMA_VERSION",
    "ArmPromptDefinitionPin",
    "ChapterAssetPin",
    "ExperimentArm",
    "ExperimentArmManifestError",
    "ExperimentArmSnapshot",
    "JourneyDatasetPin",
    "ModelConfigPin",
    "RelationshipProfilePin",
    "load_r5_experiment_arms",
]

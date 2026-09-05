"""Deterministic Quest v4 validation and impact-based evidence policy."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from app.api.errors import AdminApiError
from app.domain.admin import DraftEvidence
from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    CharacterPackInvalid,
    RevisionDocument,
    snapshot_digest,
)

QUEST_SCHEMA_VERSION = "character-quest-v4"
PROGRESSION_STAGES = ("STRANGER", "ACQUAINTANCE", "FLIRTING")
CHAPTER_DOCUMENT_TYPES = frozenset(
    {
        "CHAPTER_ASSET",
        "CHAPTER_DEFINITION",
        "GENERATION_PROFILE",
        "RELATIONSHIP_PROFILE",
        "SPLIT_PROMPT_BUNDLE",
    }
)


@dataclass(frozen=True, slots=True)
class ValidationFinding:
    code: str
    document: str
    field: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "document": self.document, "field": self.field}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ValidationFinding:
        return cls(str(value["code"]), str(value["document"]), str(value["field"]))


@dataclass(frozen=True, slots=True)
class ValidationReport:
    closure_digest: str
    character_uid: uuid.UUID
    progression_chapter_uids: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
    free_chat_chapter_uids: tuple[uuid.UUID, ...]
    findings: tuple[ValidationFinding, ...]
    free_chat_backgrounds: tuple[tuple[uuid.UUID, tuple[str, ...]], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": "authoring-validation-report-v1",
            "closureDigest": self.closure_digest,
            "characterUid": str(self.character_uid),
            "progressionChapterUids": [str(value) for value in self.progression_chapter_uids],
            "freeChatChapterUids": [str(value) for value in self.free_chat_chapter_uids],
            "freeChatBackgrounds": [
                {"chapterUid": str(chapter_uid), "backgrounds": list(backgrounds)}
                for chapter_uid, backgrounds in self.free_chat_backgrounds
            ],
            "findings": [finding.to_dict() for finding in self.findings],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ValidationReport:
        if value.get("schemaVersion") != "authoring-validation-report-v1":
            raise ValueError("validation report schema is unsupported")
        closure_digest = value.get("closureDigest")
        if (
            not isinstance(closure_digest, str)
            or len(closure_digest) != 64
            or any(character not in "0123456789abcdef" for character in closure_digest)
        ):
            raise ValueError("validation closure digest is invalid")
        progression = tuple(
            _uuid_from_wire(item, "validation.progressionChapterUids")
            for item in value["progressionChapterUids"]
        )
        if len(progression) != 3:
            raise ValueError("validation report progression must contain three chapters")
        free_chat = tuple(
            _uuid_from_wire(item, "validation.freeChatChapterUids")
            for item in value["freeChatChapterUids"]
        )
        if not free_chat or len(set(progression + free_chat)) != len(progression) + len(free_chat):
            raise ValueError("validation report chapter UIDs are invalid")
        background_items = value.get("freeChatBackgrounds")
        if not isinstance(background_items, list):
            raise ValueError("validation free-chat backgrounds must be a list")
        backgrounds: list[tuple[uuid.UUID, tuple[str, ...]]] = []
        for item in background_items:
            if not isinstance(item, Mapping):
                raise ValueError("validation free-chat background entry must be an object")
            names = item.get("backgrounds")
            if (
                not isinstance(names, list)
                or not names
                or not all(isinstance(name, str) and name for name in names)
                or len(names) != len(set(names))
            ):
                raise ValueError("validation free-chat backgrounds must be strings")
            backgrounds.append(
                (
                    _uuid_from_wire(item.get("chapterUid"), "validation.chapterUid"),
                    tuple(names),
                )
            )
        if len(backgrounds) != len(free_chat) or {
            chapter_uid for chapter_uid, _names in backgrounds
        } != set(free_chat):
            raise ValueError("validation free-chat background closure is incomplete")
        raw_findings = value.get("findings")
        if not isinstance(raw_findings, list):
            raise ValueError("validation findings must be a list")
        return cls(
            closure_digest=closure_digest,
            character_uid=_uuid_from_wire(value["characterUid"], "validation.characterUid"),
            progression_chapter_uids=(progression[0], progression[1], progression[2]),
            free_chat_chapter_uids=free_chat,
            findings=tuple(ValidationFinding.from_dict(item) for item in raw_findings),
            free_chat_backgrounds=tuple(backgrounds),
        )


@dataclass(frozen=True, slots=True)
class EvidenceRequirement:
    scenario: str
    target_chapter_uid: uuid.UUID | None = None
    identity: str = ""


class ValidationRepository(Protocol):
    async def get_revision(self, revision_id: str) -> AuthoringRevision | None: ...

    async def get_project(self, project_id: str) -> AuthoringProject | None: ...

    async def set_revision_validation(
        self,
        revision_id: str,
        snapshot_digest: str,
        state: str,
        report: dict[str, Any],
    ) -> None: ...


class LedgerClient(Protocol):
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger: ...


class _InvalidPack(ValueError):
    def __init__(self, document: str, field: str, code: str = "INVALID") -> None:
        self.finding = ValidationFinding(code, document, field)
        super().__init__(f"{document}:{field}")


class ValidationService:
    def __init__(self, repository: ValidationRepository, api_svc: LedgerClient) -> None:
        self.repository = repository
        self.api_svc = api_svc
        self._last_report: ValidationReport | None = None

    async def validate_revision(self, revision_id: str) -> ValidationReport:
        self._last_report = None
        revision = await _dependency(self.repository.get_revision(revision_id))
        if revision is None:
            raise AuthoringProjectNotFound()
        project = await _dependency(self.repository.get_project(revision.project_id))
        if project is None:
            raise AuthoringProjectNotFound()
        try:
            ledger = await _dependency(
                self.api_svc.get_authoring_ledger(project.platform_character_id)
            )
            _validate_ledger_identity(project, ledger)
            report = validate_snapshot(revision, ledger)
        except PlatformLedgerMismatch:
            invalid_report = {
                "schemaVersion": "authoring-validation-report-v1",
                "findings": [
                    ValidationFinding(
                        "PLATFORM_LEDGER_MISMATCH",
                        "PLATFORM_LEDGER",
                        "chapterSlots",
                    ).to_dict()
                ],
            }
            await _dependency(
                self.repository.set_revision_validation(
                    revision.id,
                    revision.snapshot_digest,
                    "INVALID",
                    invalid_report,
                )
            )
            raise
        except _InvalidPack as error:
            invalid_report = {
                "schemaVersion": "authoring-validation-report-v1",
                "findings": [error.finding.to_dict()],
            }
            await _dependency(
                self.repository.set_revision_validation(
                    revision.id,
                    revision.snapshot_digest,
                    "INVALID",
                    invalid_report,
                )
            )
            raise CharacterPackInvalid(error.finding.document) from None
        await _dependency(
            self.repository.set_revision_validation(
                revision.id,
                revision.snapshot_digest,
                "VALIDATED",
                report.to_dict(),
            )
        )
        self._last_report = report
        return report

    def required_evidence(
        self, scope: ChangeScope, report: ValidationReport | None = None
    ) -> frozenset[EvidenceRequirement]:
        resolved = report or self._last_report
        return required_evidence(scope, resolved)


async def _dependency[T](operation) -> T:
    try:
        return await operation
    except AdminApiError:
        raise
    except Exception:
        raise AdminDependencyUnavailable() from None


def canonical_json(value: object) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        raise _InvalidPack("document", "body", "CANONICAL_JSON_INVALID") from None
    return encoded.encode("utf-8")


def canonical_digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def validate_snapshot(revision: AuthoringRevision, ledger: AuthoringLedger) -> ValidationReport:
    documents = revision.documents
    for item in documents:
        if canonical_digest(item.body) != item.body_sha256:
            raise _InvalidPack(item.key.document_type, "bodySha256", "DIGEST_MISMATCH")
    if snapshot_digest(documents) != revision.snapshot_digest:
        raise _InvalidPack("revision", "snapshotDigest", "DIGEST_MISMATCH")
    by_key = {item.key: item for item in documents}
    if len(by_key) != len(documents):
        raise _InvalidPack("document", "key", "DUPLICATE_DOCUMENT")
    _validate_document_uid_closure(documents, ledger)
    quest = _body(by_key, DocumentKey("QUEST", "main"))
    persona = _body(by_key, DocumentKey("PERSONA", "character"))

    if quest.get("schemaVersion") != QUEST_SCHEMA_VERSION:
        raise _InvalidPack("QUEST", "schemaVersion", "QUEST_SCHEMA_INVALID")
    quest_revision = _text(quest.get("questRevision"), "QUEST", "questRevision")
    character_uid = _uuid_from_wire(quest.get("characterUid"), "QUEST.characterUid")
    if character_uid != ledger.character_uid:
        raise PlatformLedgerMismatch()
    persona_revision = _definition_revision(persona, ("revision", "personaRevision"))
    if _text(quest.get("personaRevision"), "QUEST", "personaRevision") != persona_revision:
        raise _InvalidPack("PERSONA", "revision", "REFERENCE_MISMATCH")

    bindings = quest.get("chapters")
    if not isinstance(bindings, list) or len(bindings) != len(ledger.chapter_slots):
        raise PlatformLedgerMismatch()
    if len(bindings) < 4:
        raise _InvalidPack("QUEST", "chapters", "QUEST_SHAPE_INVALID")

    _validate_ledger_shape(ledger)
    bound_uids: list[uuid.UUID] = []
    backgrounds: list[tuple[uuid.UUID, tuple[str, ...]]] = []
    for index, (binding_value, slot) in enumerate(
        zip(bindings, ledger.chapter_slots, strict=True), 1
    ):
        if not isinstance(binding_value, Mapping):
            raise _InvalidPack("QUEST", f"chapters.{index}", "BINDING_INVALID")
        binding = binding_value
        uid = _uuid_from_wire(binding.get("chapterUid"), f"QUEST.chapters.{index}.chapterUid")
        if uid != slot.chapter_uid:
            raise PlatformLedgerMismatch()
        bound_uids.append(uid)
        definition = _body(by_key, DocumentKey("CHAPTER_DEFINITION", str(uid)))
        profile = _body(by_key, DocumentKey("RELATIONSHIP_PROFILE", str(uid)))
        expected_chapter_revision = _text(
            binding.get("chapterRevision"), "QUEST", f"chapters.{index}.chapterRevision"
        )
        if (
            _definition_revision(definition, ("chapterRevision", "revision"))
            != expected_chapter_revision
        ):
            raise _InvalidPack("CHAPTER_DEFINITION", "chapterRevision", "REFERENCE_MISMATCH")
        expected_profile_revision = _text(
            binding.get("profileRevision"), "QUEST", f"chapters.{index}.profileRevision"
        )
        if (
            _definition_revision(profile, ("revision", "profileRevision"))
            != expected_profile_revision
        ):
            raise _InvalidPack("RELATIONSHIP_PROFILE", "revision", "REFERENCE_MISMATCH")

        runtime = definition.get("runtime")
        scene = definition.get("scene")
        if not isinstance(runtime, Mapping):
            raise _InvalidPack("CHAPTER_DEFINITION", "runtime", "OBJECT_REQUIRED")
        if not isinstance(scene, Mapping):
            raise _InvalidPack("CHAPTER_DEFINITION", "scene", "OBJECT_REQUIRED")
        if runtime.get("entryStage") != slot.entry_stage:
            raise _InvalidPack("CHAPTER_DEFINITION", "runtime.entryStage", "STAGE_MISMATCH")
        if profile.get("appliesToStage") not in (None, slot.entry_stage):
            raise _InvalidPack("RELATIONSHIP_PROFILE", "appliesToStage", "STAGE_MISMATCH")

        asset_revisions = _asset_revisions(documents, uid)
        default_asset = _text(
            scene.get("chapterAssetRevision"),
            "CHAPTER_DEFINITION",
            "scene.chapterAssetRevision",
        )
        if default_asset not in asset_revisions:
            raise _InvalidPack("CHAPTER_ASSET", "chapterAssetId", "REFERENCE_MISMATCH")

        if index <= 3:
            if runtime.get("mode", "CHAPTER") != "CHAPTER":
                raise _InvalidPack("CHAPTER_DEFINITION", "runtime.mode", "MODE_MISMATCH")
            if "turnLimit" in runtime and runtime["turnLimit"] is None:
                raise _InvalidPack("CHAPTER_DEFINITION", "runtime.turnLimit", "TURN_LIMIT_INVALID")
        else:
            _validate_free_chat(runtime, scene)
            raw_backgrounds = scene.get("backgrounds")
            if not isinstance(raw_backgrounds, Mapping):
                raise _InvalidPack("CHAPTER_DEFINITION", "scene.backgrounds", "BACKGROUND_INVALID")
            if default_asset not in raw_backgrounds.values():
                raise _InvalidPack(
                    "CHAPTER_DEFINITION",
                    "scene.chapterAssetRevision",
                    "BACKGROUND_INVALID",
                )
            names: list[str] = []
            for name, asset_revision in raw_backgrounds.items():
                if not isinstance(name, str) or not name or not isinstance(asset_revision, str):
                    raise _InvalidPack(
                        "CHAPTER_DEFINITION", "scene.backgrounds", "BACKGROUND_INVALID"
                    )
                if asset_revision not in asset_revisions:
                    raise _InvalidPack("CHAPTER_ASSET", "chapterAssetId", "REFERENCE_MISMATCH")
                names.append(name)
            backgrounds.append((uid, tuple(sorted(names))))

        _validate_optional_generation_documents(by_key, uid, definition)

    if len(set(bound_uids)) != len(bound_uids):
        raise _InvalidPack("QUEST", "chapters.chapterUid", "DUPLICATE_UID")
    material = {
        "schemaVersion": "authoring-closure-v1",
        "questRevision": quest_revision,
        "characterUid": str(character_uid),
        "chapterUids": [str(value) for value in bound_uids],
        "freeChatBackgrounds": [[str(uid), list(names)] for uid, names in backgrounds],
        "definitionDigests": [
            [item.key.document_type, item.key.document_key, item.body_sha256]
            for item in sorted(
                documents,
                key=lambda value: (value.key.document_type, value.key.document_key),
            )
        ],
    }
    progression = (bound_uids[0], bound_uids[1], bound_uids[2])
    return ValidationReport(
        closure_digest=canonical_digest(material),
        character_uid=character_uid,
        progression_chapter_uids=progression,
        free_chat_chapter_uids=tuple(bound_uids[3:]),
        findings=(),
        free_chat_backgrounds=tuple(backgrounds),
    )


def _validate_ledger_identity(project: AuthoringProject, ledger: AuthoringLedger) -> None:
    uids = [slot.chapter_uid for slot in ledger.chapter_slots]
    if (
        project.platform_character_id != ledger.platform_character_id
        or project.character_uid != ledger.character_uid
        or len(uids) != len(set(uids))
    ):
        raise PlatformLedgerMismatch()


def _validate_ledger_shape(ledger: AuthoringLedger) -> None:
    slots = ledger.chapter_slots
    if len(slots) < 4 or tuple(slot.number for slot in slots) != tuple(range(1, len(slots) + 1)):
        raise PlatformLedgerMismatch()
    for index, expected_stage in enumerate(PROGRESSION_STAGES):
        slot = slots[index]
        if slot.mode != "CHAPTER" or slot.entry_stage != expected_stage or slot.turn_limit is None:
            raise PlatformLedgerMismatch()
    for slot in slots[3:]:
        if slot.mode != "FREE_CHAT" or slot.entry_stage != "DATING" or slot.turn_limit is not None:
            raise PlatformLedgerMismatch()


def _validate_free_chat(runtime: Mapping[str, Any], scene: Mapping[str, Any]) -> None:
    if runtime.get("mode") != "FREE_CHAT" or runtime.get("entryStage") != "DATING":
        raise _InvalidPack("CHAPTER_DEFINITION", "runtime.mode", "FREE_CHAT_INVALID")
    if runtime.get("targetStage") not in (None, "DATING"):
        raise _InvalidPack("CHAPTER_DEFINITION", "runtime.targetStage", "FREE_CHAT_INVALID")
    if runtime.get("turnLimit") is not None:
        raise _InvalidPack("CHAPTER_DEFINITION", "runtime.turnLimit", "TURN_LIMIT_INVALID")
    for field in (
        "initialState",
        "terminalAction",
        "gate",
        "settlementRuleSetVersion",
        "metricCatalogVersion",
    ):
        if runtime.get(field) is not None:
            raise _InvalidPack("CHAPTER_DEFINITION", f"runtime.{field}", "FREE_CHAT_INVALID")
    if runtime.get("completionEvents", []) != []:
        raise _InvalidPack("CHAPTER_DEFINITION", "runtime.completionEvents", "FREE_CHAT_INVALID")
    backgrounds = scene.get("backgrounds")
    if not isinstance(backgrounds, Mapping) or not backgrounds:
        raise _InvalidPack("CHAPTER_DEFINITION", "scene.backgrounds", "BACKGROUND_INVALID")


def _validate_optional_generation_documents(
    documents: Mapping[DocumentKey, RevisionDocument],
    chapter_uid: uuid.UUID,
    definition: Mapping[str, Any],
) -> None:
    bundle = documents.get(DocumentKey("SPLIT_PROMPT_BUNDLE", str(chapter_uid)))
    expected_bundle = definition.get("splitPromptBundleRevision")
    if expected_bundle is not None:
        if (
            bundle is None
            or not isinstance(expected_bundle, str)
            or _definition_revision(bundle.body, ("revision", "splitPromptBundleRevision"))
            != expected_bundle
        ):
            raise _InvalidPack("SPLIT_PROMPT_BUNDLE", "revision", "REFERENCE_MISMATCH")
    elif bundle is not None:
        raise _InvalidPack("SPLIT_PROMPT_BUNDLE", "revision", "REFERENCE_MISMATCH")

    generation = documents.get(DocumentKey("GENERATION_PROFILE", str(chapter_uid)))
    expected_generation = definition.get("generationProfileRevision")
    if expected_generation is not None:
        if (
            generation is None
            or _definition_revision(generation.body, ("revision", "generationProfileRevision"))
            != expected_generation
        ):
            raise _InvalidPack("GENERATION_PROFILE", "revision", "REFERENCE_MISMATCH")
    elif generation is not None:
        raise _InvalidPack("GENERATION_PROFILE", "revision", "REFERENCE_MISMATCH")
    if generation is not None and expected_bundle is not None:
        pinned_bundle = generation.body.get("splitPromptBundleRevision")
        if pinned_bundle is not None and pinned_bundle != expected_bundle:
            raise _InvalidPack(
                "GENERATION_PROFILE", "splitPromptBundleRevision", "REFERENCE_MISMATCH"
            )


def _validate_document_uid_closure(
    documents: tuple[RevisionDocument, ...],
    ledger: AuthoringLedger,
) -> None:
    ledger_uids = {slot.chapter_uid for slot in ledger.chapter_slots}
    for document in documents:
        key = document.key
        if key.document_type == "PERSONA":
            if key != DocumentKey("PERSONA", "character"):
                raise _InvalidPack("PERSONA", "key", "DOCUMENT_KEY_INVALID")
            continue
        if key.document_type == "QUEST":
            if key != DocumentKey("QUEST", "main"):
                raise _InvalidPack("QUEST", "key", "DOCUMENT_KEY_INVALID")
            continue
        if key.document_type not in CHAPTER_DOCUMENT_TYPES:
            raise _InvalidPack(key.document_type, "key", "DOCUMENT_TYPE_INVALID")
        raw_uid, separator, suffix = key.document_key.partition(":")
        if key.document_type == "CHAPTER_ASSET":
            if not separator or not suffix:
                raise _InvalidPack(key.document_type, "key", "DOCUMENT_KEY_INVALID")
        elif separator:
            raise _InvalidPack(key.document_type, "key", "DOCUMENT_KEY_INVALID")
        try:
            chapter_uid = uuid.UUID(raw_uid)
        except ValueError:
            raise _InvalidPack(key.document_type, "key", "UID_INVALID") from None
        if str(chapter_uid) != raw_uid:
            raise _InvalidPack(key.document_type, "key", "UID_INVALID")
        if chapter_uid not in ledger_uids:
            raise PlatformLedgerMismatch()


def _body(documents: Mapping[DocumentKey, RevisionDocument], key: DocumentKey) -> dict[str, Any]:
    document = documents.get(key)
    if document is None or not isinstance(document.body, dict):
        raise _InvalidPack(key.document_type, "body", "DOCUMENT_MISSING")
    return document.body


def _asset_revisions(
    documents: Iterable[RevisionDocument], chapter_uid: uuid.UUID
) -> frozenset[str]:
    prefix = f"{chapter_uid}:"
    revisions = set()
    for document in documents:
        if (
            document.key.document_type != "CHAPTER_ASSET"
            or not document.key.document_key.startswith(prefix)
        ):
            continue
        revisions.add(
            _definition_revision(
                document.body,
                ("chapterAssetId", "revision", "chapterAssetRevision"),
            )
        )
    return frozenset(revisions)


def _definition_revision(body: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = body.get(field)
        if isinstance(value, str) and value.strip():
            return value
    raise _InvalidPack("document", fields[0], "REVISION_MISSING")


def _text(value: Any, document: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _InvalidPack(document, field, "TEXT_INVALID")
    return value


def _uuid_from_wire(value: Any, field: str) -> uuid.UUID:
    if not isinstance(value, str):
        raise _InvalidPack("QUEST", field, "UID_INVALID")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise _InvalidPack("QUEST", field, "UID_INVALID") from None
    if str(parsed) != value:
        raise _InvalidPack("QUEST", field, "UID_INVALID")
    return parsed


def required_evidence(
    scope: ChangeScope,
    report: ValidationReport | None = None,
) -> frozenset[EvidenceRequirement]:
    if report is None and (scope.kind is ChangeType.INITIAL_CHARACTER or bool(scope.chapter_uids)):
        raise CharacterPackInvalid("revision")
    backgrounds = {} if report is None else dict(report.free_chat_backgrounds)
    free_chat_uids = frozenset() if report is None else frozenset(report.free_chat_chapter_uids)
    requirements: set[EvidenceRequirement] = set()
    if scope.kind is ChangeType.INITIAL_CHARACTER:
        requirements.update(
            {
                EvidenceRequirement("FULL_JOURNEY", identity="journey-1"),
                EvidenceRequirement("FULL_JOURNEY", identity="journey-2"),
            }
        )
        for chapter_uid, names in backgrounds.items():
            requirements.update(
                EvidenceRequirement("FREE_CHAT_BACKGROUND", chapter_uid, name) for name in names
            )
        return frozenset(requirements)
    if scope.kind is ChangeType.CHARACTER_REVISION:
        return frozenset(
            {
                EvidenceRequirement("CHARACTER_DIALOGUE", identity="representative"),
                EvidenceRequirement("SAFETY_STYLE", identity="common"),
            }
        )
    if scope.kind is ChangeType.QUEST_REVISION:
        requirements.add(EvidenceRequirement("QUEST_PATH", identity="changed-path"))
    for chapter_uid in scope.chapter_uids:
        if chapter_uid in free_chat_uids:
            requirements.update(
                EvidenceRequirement("FREE_CHAT_BACKGROUND", chapter_uid, name)
                for name in backgrounds.get(chapter_uid, ())
            )
        else:
            requirements.add(
                EvidenceRequirement("CHAPTER_FLOW", chapter_uid, "entry-progress-exit")
            )
    return frozenset(requirements)


def missing_evidence(
    requirements: frozenset[EvidenceRequirement],
    evidence: Iterable[DraftEvidence],
) -> frozenset[EvidenceRequirement]:
    active = tuple(item for item in evidence if item.active and item.passed)
    missing: set[EvidenceRequirement] = set()
    journeys = sorted({item.run_id for item in active if item.scenario == "FULL_JOURNEY"})
    journey_requirements = sorted(
        (item for item in requirements if item.scenario == "FULL_JOURNEY"),
        key=lambda item: item.identity,
    )
    if len(journeys) < len(journey_requirements):
        missing.update(journey_requirements[len(journeys) :])
    for requirement in requirements:
        if requirement.scenario == "FULL_JOURNEY":
            continue
        found = False
        for item in active:
            if (
                item.scenario != requirement.scenario
                or item.target_chapter_uid != requirement.target_chapter_uid
            ):
                continue
            if requirement.scenario == "FREE_CHAT_BACKGROUND":
                found = item.background == requirement.identity
            else:
                found = True
            if found:
                break
        if not found:
            missing.add(requirement)
    return frozenset(missing)


__all__ = [
    "EvidenceRequirement",
    "ValidationFinding",
    "ValidationReport",
    "ValidationService",
    "canonical_digest",
    "canonical_json",
    "missing_evidence",
    "required_evidence",
    "validate_snapshot",
]

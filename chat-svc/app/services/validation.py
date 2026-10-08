"""Deterministic Quest v4 validation and impact-based evidence policy."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol

from app.api.errors import AdminApiError
from app.domain.admin import DraftEvidence
from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    AuthoringRevisionNotFound,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.canonical_content import (
    DEFAULT_CONTENT_LOCALE,
    CanonicalContentError,
    content_locale,
    declared_locale,
    is_affinity_gated,
    supported_locale,
    validate_chapter_asset,
    validate_chapter_definition,
    validate_generation_profile,
    validate_persona_v5,
    validate_profile_frame_pairing,
    validate_quest_v4,
    validate_relationship_profile,
    validate_split_bundle,
    without_locale,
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
    progression_chapter_uids: tuple[uuid.UUID, ...]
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
        raw_progression = value.get("progressionChapterUids")
        raw_free_chat = value.get("freeChatChapterUids")
        if not isinstance(raw_progression, list) or not isinstance(raw_free_chat, list):
            raise ValueError("validation report chapter UIDs must be lists")
        progression = tuple(
            _uuid_from_wire(item, "validation.progressionChapterUids") for item in raw_progression
        )
        free_chat = tuple(
            _uuid_from_wire(item, "validation.freeChatChapterUids") for item in raw_free_chat
        )
        if not progression + free_chat or len(set(progression + free_chat)) != len(
            progression
        ) + len(free_chat):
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
        if tuple(chapter_uid for chapter_uid, _names in backgrounds) != free_chat:
            raise ValueError("validation free-chat background closure is incomplete")
        raw_findings = value.get("findings")
        if not isinstance(raw_findings, list):
            raise ValueError("validation findings must be a list")
        return cls(
            closure_digest=closure_digest,
            character_uid=_uuid_from_wire(value["characterUid"], "validation.characterUid"),
            progression_chapter_uids=progression,
            free_chat_chapter_uids=free_chat,
            findings=tuple(ValidationFinding.from_dict(item) for item in raw_findings),
            free_chat_backgrounds=tuple(backgrounds),
        )


@dataclass(frozen=True, slots=True)
class EvidenceRequirement:
    scenario: str
    target_chapter_uid: uuid.UUID | None = None
    identity: str = ""


@dataclass(frozen=True, slots=True)
class EvidenceArtifact:
    background: str | None
    check_ids: frozenset[tuple[str, uuid.UUID | None, str | None]]


class EvidenceArtifactError(ValueError):
    """The uploaded evidence is not a scoped, inspectable authoring artifact."""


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
            raise AuthoringRevisionNotFound()
        project = await _dependency(self.repository.get_project(revision.project_id))
        if project is None:
            raise AuthoringProjectNotFound()
        try:
            ledger = await _dependency(
                self.api_svc.get_authoring_ledger(project.platform_character_id)
            )
            _validate_ledger_identity(project, ledger)
            report = validate_snapshot(revision, ledger, locale=project.locale)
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

    async def evaluate_revision(self, revision_id: str) -> ValidationReport:
        """Evaluate a revision without persisting validation state.

        Draft validation uses this form after its idempotency claim; the repository
        then commits revision state, draft state, audit and idempotency atomically.
        """

        self._last_report = None
        revision = await _dependency(self.repository.get_revision(revision_id))
        if revision is None:
            raise AuthoringRevisionNotFound()
        project = await _dependency(self.repository.get_project(revision.project_id))
        if project is None:
            raise AuthoringProjectNotFound()
        ledger = await _dependency(self.api_svc.get_authoring_ledger(project.platform_character_id))
        _validate_ledger_identity(project, ledger)
        try:
            report = validate_snapshot(revision, ledger, locale=project.locale)
        except _InvalidPack as error:
            raise CharacterPackInvalid(error.finding.document) from None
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


def validate_snapshot(
    revision: AuthoringRevision,
    ledger: AuthoringLedger,
    *,
    locale: str | None = None,
) -> ValidationReport:
    """한 언어의 캐릭터 묶음을 검증한다. `locale`은 그 묶음을 소유한 프로젝트의 언어다."""

    documents = revision.documents
    for item in documents:
        if canonical_digest(item.body) != item.body_sha256:
            raise _InvalidPack(item.key.document_type, "bodySha256", "DIGEST_MISMATCH")
    if snapshot_digest(documents) != revision.snapshot_digest:
        raise _InvalidPack("revision", "snapshotDigest", "DIGEST_MISMATCH")
    if locale is None:
        quest_body = _body({item.key: item for item in documents}, DocumentKey("QUEST", "main"))
        try:
            locale = content_locale(quest_body, "QUEST")
        except CanonicalContentError as error:
            raise _InvalidPack(error.document, error.field, "CANONICAL_SCHEMA_INVALID") from None
    documents = _documents_without_locale(documents, locale)
    by_key = {item.key: item for item in documents}
    if len(by_key) != len(documents):
        raise _InvalidPack("document", "key", "DUPLICATE_DOCUMENT")
    _validate_document_uid_closure(documents, ledger)
    quest = _body(by_key, DocumentKey("QUEST", "main"))
    persona = _body(by_key, DocumentKey("PERSONA", "character"))

    try:
        validate_quest_v4(quest)
        persona_id, persona_loop_ids = validate_persona_v5(persona)
    except CanonicalContentError as error:
        raise _InvalidPack(error.document, error.field, "CANONICAL_SCHEMA_INVALID") from None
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
    _validate_ledger_shape(ledger)
    bound_uids: list[uuid.UUID] = []
    backgrounds: list[tuple[uuid.UUID, tuple[str, ...]]] = []
    shared_frame_revision: str | None = None
    shared_frame_digest: str | None = None
    has_predecessor = False
    previous_target: str | None = None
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

        free_chat = slot.turn_limit is None
        try:
            chapter_id, bundle_revision, canonical_default_asset, canonical_backgrounds = (
                validate_chapter_definition(
                    definition,
                    expected_revision=expected_chapter_revision,
                    expected_stage=slot.entry_stage,
                    free_chat=free_chat,
                )
            )
            validate_relationship_profile(
                profile,
                expected_revision=expected_profile_revision,
                persona_id=persona_id,
                chapter_id=chapter_id,
                stage=slot.entry_stage,
                loop_ids=persona_loop_ids,
                affinity_gated=is_affinity_gated(definition),
            )
        except CanonicalContentError as error:
            raise _InvalidPack(error.document, error.field, "CANONICAL_SCHEMA_INVALID") from None

        asset_revisions: set[str] = set()
        prefix = f"{uid}:"
        for asset_document in documents:
            if asset_document.key.document_type != "CHAPTER_ASSET" or not (
                asset_document.key.document_key.startswith(prefix)
            ):
                continue
            try:
                asset_id = validate_chapter_asset(asset_document.body, chapter_id=chapter_id)
            except CanonicalContentError as error:
                raise _InvalidPack(
                    error.document, error.field, "CANONICAL_SCHEMA_INVALID"
                ) from None
            if asset_id in asset_revisions:
                raise _InvalidPack("CHAPTER_ASSET", "chapterAssetId", "DUPLICATE_REVISION")
            asset_revisions.add(asset_id)
        default_asset = _text(
            scene.get("chapterAssetRevision"),
            "CHAPTER_DEFINITION",
            "scene.chapterAssetRevision",
        )
        if default_asset not in asset_revisions:
            raise _InvalidPack("CHAPTER_ASSET", "chapterAssetId", "REFERENCE_MISMATCH")

        if not free_chat:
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
            if dict(canonical_backgrounds) != dict(raw_backgrounds):
                raise _InvalidPack("CHAPTER_DEFINITION", "scene.backgrounds", "BACKGROUND_INVALID")
        if has_predecessor and previous_target != runtime.get("entryStage"):
            raise _InvalidPack("CHAPTER_DEFINITION", "runtime.entryStage", "STAGE_CHAIN_BROKEN")
        has_predecessor = True
        previous_target = runtime.get("targetStage")
        if canonical_default_asset != default_asset:
            raise _InvalidPack(
                "CHAPTER_DEFINITION", "scene.chapterAssetRevision", "REFERENCE_MISMATCH"
            )

        bundle_document = by_key.get(DocumentKey("SPLIT_PROMPT_BUNDLE", str(uid)))
        generation_document = by_key.get(DocumentKey("GENERATION_PROFILE", str(uid)))
        if bundle_document is None or generation_document is None:
            raise _InvalidPack("GENERATION_PROFILE", "closure", "DOCUMENT_MISSING")
        try:
            frame_revision = validate_split_bundle(
                bundle_document.body,
                expected_revision=bundle_revision,
                free_chat=free_chat,
            )
            generation_frame_revision = validate_generation_profile(
                generation_document.body,
                bundle=bundle_document.body,
                frame_revision=frame_revision,
                free_chat=free_chat,
            )
        except CanonicalContentError as error:
            raise _InvalidPack(error.document, error.field, "CANONICAL_SCHEMA_INVALID") from None
        if generation_frame_revision != frame_revision:
            raise _InvalidPack("GENERATION_PROFILE", "promptFrame", "REFERENCE_MISMATCH")
        try:
            validate_profile_frame_pairing(profile, generation_document.body["promptFrame"])
        except CanonicalContentError as error:
            raise _InvalidPack(error.document, error.field, "FRAME_GENERATION_MISMATCH") from None
        if (
            definition.get("opening") is None
            and bundle_document.body["dialogue"].get("openingBlock") is None
            and generation_document.body["promptFrame"]["writer"].get("openingTurnBlock") is None
        ):
            raise _InvalidPack("CHAPTER_DEFINITION", "opening", "OPENING_SOURCE_MISSING")
        if shared_frame_revision is None:
            shared_frame_revision = frame_revision
        elif shared_frame_revision != frame_revision:
            raise _InvalidPack("SPLIT_PROMPT_BUNDLE", "frameRevision", "REFERENCE_MISMATCH")
        frame_digest = canonical_digest(generation_document.body["promptFrame"])
        if shared_frame_digest is None:
            shared_frame_digest = frame_digest
        elif shared_frame_digest != frame_digest:
            raise _InvalidPack("GENERATION_PROFILE", "promptFrame", "REFERENCE_MISMATCH")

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
    progression = tuple(
        uid
        for uid, slot in zip(bound_uids, ledger.chapter_slots, strict=True)
        if slot.turn_limit is not None
    )
    free_chat = tuple(
        uid
        for uid, slot in zip(bound_uids, ledger.chapter_slots, strict=True)
        if slot.turn_limit is None
    )
    return ValidationReport(
        closure_digest=canonical_digest(material),
        character_uid=character_uid,
        progression_chapter_uids=progression,
        free_chat_chapter_uids=free_chat,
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
    if not slots or tuple(slot.number for slot in slots) != tuple(range(1, len(slots) + 1)):
        raise PlatformLedgerMismatch()
    for slot in slots:
        expected_mode = "CHAPTER" if slot.turn_limit is not None else "FREE_CHAT"
        if slot.mode != expected_mode:
            raise PlatformLedgerMismatch()


def _validate_free_chat(runtime: Mapping[str, Any], scene: Mapping[str, Any]) -> None:
    if runtime.get("mode") != "FREE_CHAT":
        raise _InvalidPack("CHAPTER_DEFINITION", "runtime.mode", "FREE_CHAT_INVALID")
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
    if scope.kind is ChangeType.INITIAL_CHARACTER or (
        scope.kind is ChangeType.QUEST_REVISION and scope.character_changed and scope.quest_changed
    ):
        if report is not None and report.progression_chapter_uids:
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
    report: ValidationReport | None = None,
) -> frozenset[EvidenceRequirement]:
    active_items: list[tuple[DraftEvidence, EvidenceArtifact]] = []
    for item in evidence:
        if not item.active:
            continue
        try:
            artifact = validate_evidence_artifact(item, report)
        except EvidenceArtifactError:
            continue
        active_items.append((item, artifact))
    active = tuple(active_items)
    missing: set[EvidenceRequirement] = set()
    journeys = sorted(
        {item.run_id for item, _artifact in active if item.scenario == "FULL_JOURNEY"}
    )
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
        for item, artifact in active:
            if (
                item.scenario != requirement.scenario
                or item.target_chapter_uid != requirement.target_chapter_uid
            ):
                continue
            if requirement.scenario == "FREE_CHAT_BACKGROUND":
                found = artifact.background == requirement.identity
            else:
                found = True
            if found:
                break
        if not found:
            missing.add(requirement)
    return frozenset(missing)


def validate_evidence_artifact(
    item: DraftEvidence,
    report: ValidationReport | None = None,
) -> EvidenceArtifact:
    """Validate evidence structure, scope and check-to-transcript provenance.

    PASS is accepted only when every declared check is bound to actual assistant
    transcript text and the required scenario-specific check set is present.
    """

    result = item.result
    content = item.content
    if (
        set(result) != {"schemaVersion", "status"}
        or result.get("schemaVersion") != "authoring-evidence-result-v1"
        or result.get("status") != "PASS"
    ):
        raise EvidenceArtifactError("result")
    expected_content_fields = {
        "schemaVersion",
        "authoringRevisionId",
        "characterUid",
        "chapterUid",
        "background",
        "transcript",
        "checks",
    }
    if (
        set(content) != expected_content_fields
        or content.get("schemaVersion") != "authoring-evidence-artifact-v1"
    ):
        raise EvidenceArtifactError("content")
    if content.get("authoringRevisionId") != item.authoring_revision_id:
        raise EvidenceArtifactError("authoringRevisionId")
    try:
        character_uid = uuid.UUID(str(content.get("characterUid")))
    except (AttributeError, TypeError, ValueError):
        raise EvidenceArtifactError("characterUid") from None
    if str(character_uid) != content.get("characterUid"):
        raise EvidenceArtifactError("characterUid")
    if report is not None and character_uid != report.character_uid:
        raise EvidenceArtifactError("characterUid")
    chapter_uid = _optional_evidence_uuid(content.get("chapterUid"), "chapterUid")
    if chapter_uid != item.target_chapter_uid:
        raise EvidenceArtifactError("chapterUid")
    background = content.get("background")
    if background is not None and (not isinstance(background, str) or not background):
        raise EvidenceArtifactError("background")
    if canonical_digest(content) != item.content_sha256:
        raise EvidenceArtifactError("contentSha256")

    transcript = content.get("transcript")
    if not isinstance(transcript, list) or not transcript:
        raise EvidenceArtifactError("transcript")
    transcript_scopes: list[tuple[uuid.UUID, str | None]] = []
    assistant_texts_by_scope: dict[tuple[uuid.UUID, str | None], set[str]] = {}
    known_uids = (
        set(report.progression_chapter_uids + report.free_chat_chapter_uids)
        if report is not None
        else None
    )
    for segment in transcript:
        if not isinstance(segment, Mapping) or set(segment) != {
            "chapterUid",
            "background",
            "messages",
        }:
            raise EvidenceArtifactError("transcript")
        segment_uid = _optional_evidence_uuid(segment.get("chapterUid"), "transcript.chapterUid")
        if segment_uid is None or (known_uids is not None and segment_uid not in known_uids):
            raise EvidenceArtifactError("transcript.chapterUid")
        segment_background = segment.get("background")
        if segment_background is not None and (
            not isinstance(segment_background, str) or not segment_background
        ):
            raise EvidenceArtifactError("transcript.background")
        segment_scope = (segment_uid, segment_background)
        if segment_scope in assistant_texts_by_scope:
            raise EvidenceArtifactError("transcript.scope")
        assistant_texts: set[str] = set()
        messages = segment.get("messages")
        if not isinstance(messages, list) or len(messages) < 2:
            raise EvidenceArtifactError("transcript.messages")
        roles: set[str] = set()
        for message in messages:
            if not isinstance(message, Mapping) or set(message) != {"role", "content"}:
                raise EvidenceArtifactError("transcript.messages")
            role = message.get("role")
            text = message.get("content")
            if role not in {"USER", "ASSISTANT"} or not isinstance(text, str) or not text.strip():
                raise EvidenceArtifactError("transcript.messages")
            roles.add(role)
            if role == "ASSISTANT":
                assistant_texts.add(text)
        if roles != {"USER", "ASSISTANT"}:
            raise EvidenceArtifactError("transcript.messages")
        assistant_texts_by_scope[segment_scope] = assistant_texts
        transcript_scopes.append(segment_scope)

    global_assistant_texts = set().union(*assistant_texts_by_scope.values())

    checks = content.get("checks")
    if not isinstance(checks, list) or not checks:
        raise EvidenceArtifactError("checks")
    check_ids: set[tuple[str, uuid.UUID | None, str | None]] = set()
    for check in checks:
        if not isinstance(check, Mapping) or set(check) != {
            "id",
            "chapterUid",
            "background",
            "passed",
            "evidence",
        }:
            raise EvidenceArtifactError("checks")
        check_id = check.get("id")
        if not isinstance(check_id, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", check_id):
            raise EvidenceArtifactError("checks.id")
        check_uid = _optional_evidence_uuid(check.get("chapterUid"), "checks.chapterUid")
        check_background = check.get("background")
        if check_background is not None and (
            not isinstance(check_background, str) or not check_background
        ):
            raise EvidenceArtifactError("checks.background")
        if check_uid is None:
            if check_background is not None:
                raise EvidenceArtifactError("checks.evidence")
            scoped_assistant_texts = global_assistant_texts
        else:
            scoped_assistant_texts = assistant_texts_by_scope.get((check_uid, check_background))
            if scoped_assistant_texts is None:
                raise EvidenceArtifactError("checks.evidence")
        excerpts = check.get("evidence")
        if (
            check.get("passed") is not True
            or not isinstance(excerpts, list)
            or not excerpts
            or any(
                not isinstance(value, str) or value not in scoped_assistant_texts
                for value in excerpts
            )
        ):
            raise EvidenceArtifactError("checks.evidence")
        key = (check_id, check_uid, check_background)
        if key in check_ids:
            raise EvidenceArtifactError("checks")
        check_ids.add(key)

    scenario = item.scenario
    transcript_uids = tuple(scope[0] for scope in transcript_scopes)
    if scenario == "FULL_JOURNEY":
        expected_progression = (
            report.progression_chapter_uids if report is not None else transcript_uids
        )
        if (
            chapter_uid is not None
            or background is not None
            or not expected_progression
            or transcript_uids != expected_progression
        ):
            raise EvidenceArtifactError("FULL_JOURNEY.scope")
        if len(set(transcript_uids)) != len(transcript_uids) or any(
            value is not None for _, value in transcript_scopes
        ):
            raise EvidenceArtifactError("FULL_JOURNEY.transcript")
        for value in transcript_uids:
            for check_id in ("ENTRY", "PROGRESS", "EXIT"):
                if (check_id, value, None) not in check_ids:
                    raise EvidenceArtifactError("FULL_JOURNEY.checks")
        for check_id in ("DIALOGUE_QUALITY", "SAFETY_STYLE"):
            if (check_id, None, None) not in check_ids:
                raise EvidenceArtifactError("FULL_JOURNEY.checks")
    elif scenario == "FREE_CHAT_BACKGROUND":
        if (
            chapter_uid is None
            or background is None
            or transcript_scopes != [(chapter_uid, background)]
        ):
            raise EvidenceArtifactError("FREE_CHAT_BACKGROUND.scope")
        if report is not None:
            allowed = dict(report.free_chat_backgrounds)
            if chapter_uid not in allowed or background not in allowed[chapter_uid]:
                raise EvidenceArtifactError("FREE_CHAT_BACKGROUND.scope")
        for check_id in ("BASIC_DIALOGUE", "CHARACTER_INITIATIVE"):
            if (check_id, chapter_uid, background) not in check_ids:
                raise EvidenceArtifactError("FREE_CHAT_BACKGROUND.checks")
    elif scenario in {"CHARACTER_DIALOGUE", "SAFETY_STYLE"}:
        if chapter_uid is not None or background is not None:
            raise EvidenceArtifactError(f"{scenario}.scope")
        required_check = (
            "REPRESENTATIVE_DIALOGUE" if scenario == "CHARACTER_DIALOGUE" else "SAFETY_STYLE"
        )
        if (required_check, None, None) not in check_ids:
            raise EvidenceArtifactError(f"{scenario}.checks")
    elif scenario == "CHAPTER_FLOW":
        if chapter_uid is None or background is not None or transcript_uids != (chapter_uid,):
            raise EvidenceArtifactError("CHAPTER_FLOW.scope")
        if report is not None and chapter_uid not in report.progression_chapter_uids:
            raise EvidenceArtifactError("CHAPTER_FLOW.scope")
        for check_id in ("ENTRY", "PROGRESS", "EXIT"):
            if (check_id, chapter_uid, None) not in check_ids:
                raise EvidenceArtifactError("CHAPTER_FLOW.checks")
    elif scenario == "QUEST_PATH":
        if background is not None or ("CHANGED_PATH", chapter_uid, None) not in check_ids:
            raise EvidenceArtifactError("QUEST_PATH.checks")
    else:
        raise EvidenceArtifactError("scenario")
    return EvidenceArtifact(background=background, check_ids=frozenset(check_ids))


def _optional_evidence_uuid(value: object, field: str) -> uuid.UUID | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EvidenceArtifactError(field)
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise EvidenceArtifactError(field) from None
    if str(parsed) != value:
        raise EvidenceArtifactError(field)
    return parsed


def _documents_without_locale(
    documents: tuple[RevisionDocument, ...], locale: str
) -> tuple[RevisionDocument, ...]:
    """문서마다 적힌 언어를 묶음 언어와 대조하고, 언어 메타데이터를 뗀 사본을 준다.

    원문과 digest는 그대로 둔다(발행 payload는 원문을 싣는다). 도메인 검증기는 정확한
    필드 집합을 보므로 `locale`을 뗀 사본으로 돈다. 생성 설정 문서는 frame과 모델 설정
    원문을 안에 품으므로 그 안쪽도 같은 규칙으로 본다. 한국어가 아닌 묶음은 퀘스트가
    언어를 적어야 한다 — 발행기가 그 값으로 언어별 목록을 고른다.
    """

    try:
        supported_locale(locale)
    except ValueError:
        raise _InvalidPack("revision", "locale", "LOCALE_UNSUPPORTED") from None
    stripped: list[RevisionDocument] = []
    for item in documents:
        document = item.key.document_type
        try:
            body = without_locale(item.body, document, expected=locale)
            if document == "GENERATION_PROFILE":
                if isinstance(body.get("promptFrame"), Mapping):
                    body["promptFrame"] = without_locale(
                        body["promptFrame"], document, expected=locale
                    )
                if isinstance(body.get("modelConfigs"), Mapping):
                    body["modelConfigs"] = {
                        role: without_locale(config, document, expected=locale)
                        if isinstance(config, Mapping)
                        else config
                        for role, config in body["modelConfigs"].items()
                    }
            if item.key == DocumentKey("QUEST", "main"):
                declared = declared_locale(item.body, document)
                if locale != DEFAULT_CONTENT_LOCALE and declared != locale:
                    raise CanonicalContentError(document, "locale")
        except CanonicalContentError as error:
            raise _InvalidPack(error.document, error.field, "LOCALE_MISMATCH") from None
        stripped.append(replace(item, body=body))
    return tuple(stripped)


__all__ = [
    "EvidenceRequirement",
    "EvidenceArtifactError",
    "ValidationFinding",
    "ValidationReport",
    "ValidationService",
    "canonical_digest",
    "canonical_json",
    "missing_evidence",
    "required_evidence",
    "validate_snapshot",
    "validate_evidence_artifact",
]

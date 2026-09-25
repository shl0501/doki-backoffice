"""Safely import a published git-authored character into the Admin workspace."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.errors import AdminApiError
from app.clients.api_svc import ApiSvcClient
from app.config import Settings
from app.db.publisher import LOCK_KEY, _compile_revision
from app.db.schema import (
    audit_events,
    authoring_documents,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    chapter_versions,
    chapters,
    character_versions,
    characters,
    content_release_head,
    content_releases,
    generation_profile_versions,
    principals,
    release_chapters,
    release_characters,
    role_bindings,
)
from app.db.session import create_database_engines
from app.domain.authoring import AuthoringLedger, ChapterSlot, DocumentKey
from app.services.git_source_validation import (
    validate_active_git_packs,
    validate_git_definition_tree,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    RevisionDocument,
    snapshot_digest,
)
from app.services.validation import canonical_digest, validate_snapshot

DEFAULT_MODEL_CONFIG_REVISIONS = {
    "dialogue": "dialogue-gemini-3-6-flash-native-minimal-v1",
    # CHAT의 생성 정책(domain/prompting/models.py)과 같은 값이어야 한다. 활성 번들
    # 전부가 assessment role에 이 revision을 pin하므로, 여기가 어긋나면 generation
    # profile의 pin 검사에서 4개 role 전부 막힌다.
    "assessor": "assessor-gemini-3-6-flash-minimal-v1",
    "final": "final-dialogue-gemini-3-6-flash-minimal-v1",
    "user_final": "dialogue-gemini-3-6-flash-minimal-v1",
}
_DIRECTORIES = {
    "persona": "personas",
    "relationship_profile": "relationship_profiles",
    "quest": "quests",
    "chapter_definition": "chapter_definitions",
    "chapter_asset": "chapters",
    "activity": "activities",
    "split_prompt_bundle": "split_prompt_bundles",
    "model_config": "models",
    "prompt_frame": "prompt_frames",
}
_REVISION_FIELDS = {
    "persona": "revision",
    "relationship_profile": "revision",
    "quest": "questRevision",
    "chapter_definition": "chapterRevision",
    "chapter_asset": "chapterAssetId",
    "activity": "activityRevision",
    "split_prompt_bundle": "splitPromptBundleRevision",
    "model_config": "configVersion",
    "prompt_frame": "promptFrameRevision",
}
_DOCUMENT_SUFFIX = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
_LEGACY_FRAME_REVISION = "split-frame-r5-v1"
_CHAPTER_TURN_LIMIT = 30
_POINTER_KINDS = frozenset({"quest", "chapter_asset"})


class ImportSourceInvalid(RuntimeError):
    """The explicit source tree is malformed or not a canonical active pack."""


class ImportCharacterNotFound(ImportSourceInvalid):
    """No unique active Quest v4 exists for the authoritative character UID."""


class ImportContentVerificationFailed(RuntimeError):
    """The current Content HEAD is missing, incomplete, or internally inconsistent."""


class ImportAdminConflict(RuntimeError):
    """Admin already contains rows that are not an exact replay of this import."""


class ImportDigestMismatch(RuntimeError):
    """The explicit git source is not the content currently served by RDS."""

    def __init__(self, source_manifest_hash: str, content_manifest_hash: str) -> None:
        self.source_manifest_hash = source_manifest_hash
        self.content_manifest_hash = content_manifest_hash
        super().__init__("git source manifest does not match the published Content HEAD")


@dataclass(frozen=True, slots=True)
class ContentHeadSnapshot:
    release_id: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class CompiledGitAuthoring:
    manifest_hash: str
    character_uid: UUID
    documents: tuple[RevisionDocument, ...]


@dataclass(frozen=True, slots=True)
class ImportResult:
    mode: str
    release_id: str
    manifest_hash: str
    project_id: str | None
    revision_id: str | None
    document_count: int
    replayed: bool


@dataclass(frozen=True, slots=True)
class AdminImportOutcome:
    project_id: str
    revision_id: str
    replayed: bool


class GitCompiler(Protocol):
    def compile(self, data_dir: Path, ledger: AuthoringLedger) -> CompiledGitAuthoring: ...


class ContentReader(Protocol):
    async def verified_head(self) -> ContentHeadSnapshot: ...

    def locked_verified_head(
        self,
    ) -> AbstractAsyncContextManager[ContentHeadSnapshot]: ...


class AdminImporter(Protocol):
    async def import_initial(
        self,
        compiled: CompiledGitAuthoring,
        ledger: AuthoringLedger,
        actor: str,
    ) -> AdminImportOutcome: ...


class LedgerClient(Protocol):
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger: ...


class _GitSource:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._inventory: dict[tuple[str, str], Path] | None = None

    def active_quests(self) -> tuple[dict[str, Any], ...]:
        manifest_path = self.data_dir / "pointers" / "content-pointers-v1.json"
        manifest = self._read_json(manifest_path, allow_crlf=True)
        if set(manifest) != {"schemaVersion", "pointers"}:
            raise ImportSourceInvalid("pointer manifest fields differ")
        if manifest.get("schemaVersion") != "content-pointer-manifest-v1":
            raise ImportSourceInvalid("unsupported pointer manifest schema")
        entries = manifest.get("pointers")
        if not isinstance(entries, list):
            raise ImportSourceInvalid("pointer manifest pointers must be a list")
        inventory = self._inventory_paths()
        seen: set[tuple[str, str]] = set()
        quests: list[dict[str, Any]] = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict) or set(entry) != {
                "kind",
                "key",
                "state",
                "revision",
            }:
                raise ImportSourceInvalid(f"pointer manifest entry {index} fields differ")
            kind = entry["kind"]
            key = entry["key"]
            state = entry["state"]
            revision = entry["revision"]
            if kind not in _POINTER_KINDS or not isinstance(key, str) or not key.strip():
                raise ImportSourceInvalid(f"invalid pointer manifest entry {index}")
            identity = (kind, key)
            if identity in seen:
                raise ImportSourceInvalid(f"pointer manifest repeats {kind}/{key}")
            seen.add(identity)
            if state == "RETIRED" and revision is None:
                continue
            if (
                state != "ACTIVE"
                or not isinstance(revision, str)
                or not revision.strip()
                or (kind, revision) not in inventory
            ):
                raise ImportSourceInvalid(f"invalid pointer target/state at entry {index}")
            _validate_active_pointer_key(kind, key)
            if kind == "chapter_asset":
                continue
            quest = self.definition("quest", revision)
            if (
                quest.get("schemaVersion") != "character-quest-v4"
                or quest.get("characterUid") != key
            ):
                raise ImportSourceInvalid("active quest pointer and canonical identity differ")
            quests.append(quest)
        if not quests:
            raise ImportSourceInvalid("pointer manifest has no active quests")
        return tuple(sorted(quests, key=lambda value: str(value["characterUid"])))

    def definition(self, kind: str, revision: str) -> dict[str, Any]:
        if kind not in _DIRECTORIES:
            raise ImportSourceInvalid(f"unsupported source kind: {kind}")
        try:
            path = self._inventory_paths()[kind, revision]
        except KeyError as exc:
            raise ImportSourceInvalid(f"missing {kind} revision: {revision}") from exc
        return self._read_json(path)

    def validate_tree(self) -> None:
        validate_git_definition_tree(self.definitions())

    def definitions(self) -> dict[tuple[str, str], dict[str, Any]]:
        return {
            identity: self._read_json(path) for identity, path in self._inventory_paths().items()
        }

    def _inventory_paths(self) -> dict[tuple[str, str], Path]:
        if self._inventory is not None:
            return self._inventory
        inventory: dict[tuple[str, str], Path] = {}
        for kind, directory in _DIRECTORIES.items():
            revision_field = _REVISION_FIELDS[kind]
            for path in sorted((self.data_dir / directory).glob("*.json")):
                body = self._read_json(path)
                revision = body.get(revision_field)
                if not isinstance(revision, str) or not revision.strip():
                    raise ImportSourceInvalid(
                        f"{kind} file is missing {revision_field}: {path.name}"
                    )
                if kind != "chapter_asset" and path.stem != revision:
                    raise ImportSourceInvalid(f"{kind} file name and revision differ: {path.name}")
                identity = (kind, revision)
                previous = inventory.get(identity)
                if previous is not None:
                    raise ImportSourceInvalid(
                        f"{kind} revision is declared by two files: {previous.name}, {path.name}"
                    )
                inventory[identity] = path
        self._inventory = inventory
        return inventory

    @staticmethod
    def _read_json(path: Path, *, allow_crlf: bool = False) -> dict[str, Any]:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ImportSourceInvalid(f"missing source file: {path}") from exc
        if allow_crlf:
            # CHAT accepts universal newlines in its mutable pointer manifest only.
            raw = raw.replace(b"\r\n", b"\n")
        if raw.startswith(b"\xef\xbb\xbf") or b"\r" in raw or b"\x00" in raw:
            raise ImportSourceInvalid(f"source file encoding is not canonical: {path.name}")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ImportSourceInvalid(f"source file is not UTF-8 JSON: {path.name}") from exc
        if not isinstance(body, dict):
            raise ImportSourceInvalid(f"source file root must be an object: {path.name}")
        return body


class CanonicalGitCompiler:
    """Compile the explicit legacy data tree with the backoffice canonical compiler."""

    def __init__(self, model_config_revisions: dict[str, str] | None = None) -> None:
        self.model_config_revisions = dict(
            DEFAULT_MODEL_CONFIG_REVISIONS
            if model_config_revisions is None
            else model_config_revisions
        )
        if set(self.model_config_revisions) != {"dialogue", "assessor", "final", "user_final"}:
            raise ValueError("all four generation model roles must be pinned")

    def compile(self, data_dir: Path, ledger: AuthoringLedger) -> CompiledGitAuthoring:
        source = _GitSource(data_dir)
        try:
            source.validate_tree()
            quests = source.active_quests()
            validate_active_git_packs(quests, source.definitions())
            target_documents: tuple[RevisionDocument, ...] | None = None
            aggregate_rows: list[list[object]] = []
            membership_rows: list[list[object]] = []
            generation_hashes: dict[str, str] = {}
            character_uids: set[UUID] = set()
            chapter_owners: dict[UUID, UUID] = {}
            for quest in quests:
                character_uid = _canonical_uuid(quest.get("characterUid"), "QUEST.characterUid")
                if character_uid in character_uids:
                    raise ImportSourceInvalid(f"duplicate active characterUid: {character_uid}")
                character_uids.add(character_uid)
                documents = self._documents(source, quest)
                pack_ledger = (
                    ledger
                    if character_uid == ledger.character_uid
                    else _ledger_from_source(quest, documents)
                )
                revision = _initial_revision(documents, pack_ledger)
                validate_snapshot(revision, pack_ledger)
                compiled = _compile_revision(
                    AuthoringRevision(
                        id=revision.id,
                        project_id=revision.project_id,
                        revision_number=revision.revision_number,
                        previous_revision_id=None,
                        change_type=ChangeType.INITIAL_CHARACTER,
                        target_key=None,
                        snapshot_digest=revision.snapshot_digest,
                        validation_state="VALIDATED",
                        validation_report=None,
                        created_by=revision.created_by,
                        documents=revision.documents,
                        scope=revision.scope,
                    )
                )
                aggregate_rows.append(
                    [
                        "character",
                        str(compiled.character.character_uid),
                        compiled.character.revision,
                        compiled.character.payload_hash,
                    ]
                )
                membership_rows.append(
                    [
                        "character",
                        str(compiled.character.character_uid),
                        compiled.character.revision,
                        compiled.character.display_order,
                    ]
                )
                for chapter in compiled.chapters:
                    previous_owner = chapter_owners.get(chapter.chapter_uid)
                    if previous_owner is not None and previous_owner != chapter.character_uid:
                        raise ImportSourceInvalid(
                            f"chapterUid belongs to two characters: {chapter.chapter_uid}"
                        )
                    chapter_owners[chapter.chapter_uid] = chapter.character_uid
                    aggregate_rows.append(
                        [
                            "chapter",
                            str(chapter.chapter_uid),
                            chapter.revision,
                            chapter.payload_hash,
                        ]
                    )
                    membership_rows.append(
                        [
                            "chapter",
                            str(chapter.character_uid),
                            str(chapter.chapter_uid),
                            chapter.revision,
                            chapter.generation.revision,
                            chapter.number,
                        ]
                    )
                    previous_hash = generation_hashes.setdefault(
                        chapter.generation.revision, chapter.generation.payload_hash
                    )
                    if previous_hash != chapter.generation.payload_hash:
                        raise ImportSourceInvalid(
                            "one generation revision resolves to conflicting payloads"
                        )
                if character_uid == ledger.character_uid:
                    if target_documents is not None:
                        raise ImportCharacterNotFound(
                            "authoritative character has more than one active quest"
                        )
                    target_documents = documents
            if target_documents is None:
                raise ImportCharacterNotFound(
                    "authoritative character UID is not an active git quest"
                )
            aggregate_rows.extend(
                ["generation_profile", revision, revision, payload_hash]
                for revision, payload_hash in generation_hashes.items()
            )
            manifest_hash = canonical_digest(
                {
                    "aggregates": sorted(aggregate_rows),
                    "memberships": sorted(membership_rows),
                }
            )
            return CompiledGitAuthoring(manifest_hash, ledger.character_uid, target_documents)
        except ImportSourceInvalid:
            raise
        except Exception as exc:
            raise ImportSourceInvalid(f"canonical git source is invalid: {exc}") from exc

    def _documents(self, source: _GitSource, quest: dict[str, Any]) -> tuple[RevisionDocument, ...]:
        persona_revision = _required_text(quest.get("personaRevision"), "QUEST.personaRevision")
        documents = [
            _document("PERSONA", "character", source.definition("persona", persona_revision)),
            _document(
                "QUEST",
                "main",
                source.definition(
                    "quest", _required_text(quest.get("questRevision"), "QUEST.questRevision")
                ),
            ),
        ]
        bindings = quest.get("chapters")
        if not isinstance(bindings, list) or not bindings:
            raise ImportSourceInvalid("QUEST.chapters must be a non-empty list")
        for raw_binding in bindings:
            if not isinstance(raw_binding, dict):
                raise ImportSourceInvalid("QUEST chapter binding must be an object")
            chapter_uid = _canonical_uuid(raw_binding.get("chapterUid"), "QUEST.chapterUid")
            definition = source.definition(
                "chapter_definition",
                _required_text(raw_binding.get("chapterRevision"), "QUEST.chapterRevision"),
            )
            profile = source.definition(
                "relationship_profile",
                _required_text(raw_binding.get("profileRevision"), "QUEST.profileRevision"),
            )
            bundle_revision = _required_text(
                definition.get("splitPromptBundleRevision"),
                "CHAPTER_DEFINITION.splitPromptBundleRevision",
            )
            bundle = source.definition("split_prompt_bundle", bundle_revision)
            frame_revision = bundle.get("frameRevision", _LEGACY_FRAME_REVISION)
            frame = source.definition(
                "prompt_frame", _required_text(frame_revision, "SPLIT_PROMPT_BUNDLE.frameRevision")
            )
            configs = {
                role: source.definition("model_config", revision)
                for role, revision in self.model_config_revisions.items()
            }
            generation = {
                "promptFrame": frame,
                "promptRoles": {
                    "dialogue": bundle.get("dialogue"),
                    "assessment": bundle.get("assessment"),
                    "finalDialogue": bundle.get("finalDialogue"),
                    "compilerOptions": bundle.get("compilerOptions"),
                },
                "modelConfigs": configs,
            }
            # 추천 role은 v3 번들이 저작한 경우에만 실린다. 네 기본 role과 달리 전역
            # 기본 revision을 쓰지 않고, 번들이 pin한 revision을 그대로 따른다.
            recommendation = bundle.get("replySuggestions")
            if recommendation is not None:
                if not isinstance(recommendation, dict):
                    raise ImportSourceInvalid(
                        "SPLIT_PROMPT_BUNDLE.replySuggestions must be an object or null"
                    )
                if not isinstance(frame.get("replySuggestions"), dict):
                    raise ImportSourceInvalid(
                        "SPLIT_PROMPT_BUNDLE.replySuggestions requires a frame block"
                    )
                generation["promptRoles"]["replySuggestions"] = recommendation
                generation["modelConfigs"]["reply_suggester"] = source.definition(
                    "model_config",
                    _required_text(
                        recommendation.get("modelConfigRevision"),
                        "SPLIT_PROMPT_BUNDLE.replySuggestions.modelConfigRevision",
                    ),
                )
            uid_key = str(chapter_uid)
            documents.extend(
                [
                    _document("CHAPTER_DEFINITION", uid_key, definition),
                    _document("RELATIONSHIP_PROFILE", uid_key, profile),
                    _document("SPLIT_PROMPT_BUNDLE", uid_key, bundle),
                    _document("GENERATION_PROFILE", uid_key, generation),
                ]
            )
            scene = definition.get("scene")
            if not isinstance(scene, dict):
                raise ImportSourceInvalid("CHAPTER_DEFINITION.scene must be an object")
            if _contains_activity_reference(definition):
                raise ImportSourceInvalid(
                    "activity references are not importable into the approved authoring keys"
                )
            default_asset = _required_text(
                scene.get("chapterAssetRevision"),
                "CHAPTER_DEFINITION.scene.chapterAssetRevision",
            )
            suffix_by_revision: dict[str, str] = {}
            backgrounds = scene.get("backgrounds", {})
            if not isinstance(backgrounds, dict):
                raise ImportSourceInvalid("CHAPTER_DEFINITION.scene.backgrounds must be an object")
            for name, revision in sorted(backgrounds.items()):
                suffix = _asset_suffix(name)
                asset_revision = _required_text(revision, "CHAPTER_DEFINITION.scene.backgrounds")
                suffix_by_revision.setdefault(asset_revision, suffix)
            suffix_by_revision.setdefault(default_asset, "default")
            used_suffixes: set[str] = set()
            for asset_revision, suffix in sorted(suffix_by_revision.items()):
                if suffix in used_suffixes:
                    raise ImportSourceInvalid(f"chapter asset document key collides: {suffix}")
                used_suffixes.add(suffix)
                documents.append(
                    _document(
                        "CHAPTER_ASSET",
                        f"{uid_key}:{suffix}",
                        source.definition("chapter_asset", asset_revision),
                    )
                )
        return tuple(
            sorted(documents, key=lambda item: (item.key.document_type, item.key.document_key))
        )


def _document(document_type: str, document_key: str, body: dict[str, Any]) -> RevisionDocument:
    return RevisionDocument(DocumentKey(document_type, document_key), body, canonical_digest(body))


def _asset_suffix(value: object) -> str:
    if not isinstance(value, str):
        raise ImportSourceInvalid("chapter background key must be text")
    suffix = value.lower()
    if _DOCUMENT_SUFFIX.fullmatch(suffix) is None:
        raise ImportSourceInvalid(f"chapter background key is not canonical: {value}")
    return suffix


def _canonical_uuid(value: object, field: str) -> UUID:
    if not isinstance(value, str):
        raise ImportSourceInvalid(f"{field} must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ImportSourceInvalid(f"{field} must be a canonical UUID") from exc
    if str(parsed) != value:
        raise ImportSourceInvalid(f"{field} must be a canonical UUID")
    return parsed


def _validate_active_pointer_key(kind: str, key: str) -> None:
    try:
        parsed = UUID(key)
    except ValueError as exc:
        raise ImportSourceInvalid(
            f"active {kind} pointer key must be a canonical UUID: {key}"
        ) from exc
    if str(parsed) != key:
        raise ImportSourceInvalid(f"active {kind} pointer key must be a canonical UUID: {key}")


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ImportSourceInvalid(f"{field} must be non-empty text")
    return value


def _contains_activity_reference(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            (key in {"activityRevision", "prerequisiteActivityRevision"} and item is not None)
            or _contains_activity_reference(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_activity_reference(item) for item in value)
    return False


def _ledger_from_source(
    quest: dict[str, Any], documents: tuple[RevisionDocument, ...]
) -> AuthoringLedger:
    by_key = {document.key: document.body for document in documents}
    character_uid = _canonical_uuid(quest.get("characterUid"), "QUEST.characterUid")
    bindings = quest.get("chapters")
    if not isinstance(bindings, list):
        raise ImportSourceInvalid("QUEST.chapters must be a list")
    slots: list[ChapterSlot] = []
    for number, binding in enumerate(bindings, 1):
        if not isinstance(binding, dict):
            raise ImportSourceInvalid("QUEST chapter binding must be an object")
        chapter_uid = _canonical_uuid(binding.get("chapterUid"), "QUEST.chapterUid")
        definition = by_key[DocumentKey("CHAPTER_DEFINITION", str(chapter_uid))]
        runtime = definition.get("runtime")
        if not isinstance(runtime, dict):
            raise ImportSourceInvalid("CHAPTER_DEFINITION.runtime must be an object")
        mode = runtime.get("mode", "CHAPTER")
        entry_stage = _required_text(runtime.get("entryStage"), "runtime.entryStage")
        slots.append(
            ChapterSlot(
                number,
                chapter_uid,
                _required_text(mode, "runtime.mode"),
                entry_stage,
                _CHAPTER_TURN_LIMIT if mode == "CHAPTER" else None,
                binding.get("chapterSlug"),
            )
        )
    return AuthoringLedger(1, character_uid, False, False, tuple(slots))


def _initial_revision(
    documents: tuple[RevisionDocument, ...], ledger: AuthoringLedger
) -> AuthoringRevision:
    return AuthoringRevision(
        id="git-import-validation",
        project_id="git-import-validation",
        revision_number=1,
        previous_revision_id=None,
        change_type=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        snapshot_digest=snapshot_digest(documents),
        validation_state="PENDING",
        validation_report=None,
        created_by="git-import-validation",
        documents=documents,
        scope=ChangeScope(
            ChangeType.INITIAL_CHARACTER,
            True,
            tuple(slot.chapter_uid for slot in ledger.chapter_slots),
            True,
        ),
    )


class ReadOnlyContentHeadReader:
    """Recompute Content HEAD integrity inside a PostgreSQL READ ONLY transaction."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def verified_head(self) -> ContentHeadSnapshot:
        try:
            async with self.engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(sa.text("SET TRANSACTION READ ONLY"))
                    return await self._read_verified_head(connection)
        except ImportContentVerificationFailed:
            raise
        except Exception:
            raise ImportContentVerificationFailed("Content HEAD verification failed") from None

    @asynccontextmanager
    async def locked_verified_head(self) -> AsyncIterator[ContentHeadSnapshot]:
        """Verify HEAD while excluding the publisher until the caller finishes."""

        async with self.engine.connect() as connection:
            async with connection.begin():
                try:
                    await connection.execute(sa.text("SET TRANSACTION READ ONLY"))
                    await connection.execute(
                        sa.text("SELECT pg_advisory_xact_lock(:key)"),
                        {"key": LOCK_KEY},
                    )
                    head = await self._read_verified_head(connection)
                except ImportContentVerificationFailed:
                    raise
                except Exception:
                    raise ImportContentVerificationFailed(
                        "Content HEAD verification failed"
                    ) from None
                yield head

    async def _read_verified_head(self, connection: AsyncConnection) -> ContentHeadSnapshot:
        head = (
            (
                await connection.execute(
                    sa.select(
                        content_release_head.c.release_id,
                        content_releases.c.manifest_hash,
                    )
                    .join(
                        content_releases,
                        content_releases.c.id == content_release_head.c.release_id,
                    )
                    .where(content_release_head.c.singleton == 1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if head is None:
            raise ImportContentVerificationFailed("Content HEAD is missing")
        release_id = head["release_id"]
        raw_character_count = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(release_characters)
            .where(release_characters.c.release_id == release_id)
        )
        character_rows = (
            (
                await connection.execute(
                    sa.select(
                        release_characters.c.character_uid,
                        release_characters.c.display_order,
                        character_versions.c.revision,
                        character_versions.c.slug,
                        character_versions.c.name,
                        character_versions.c.tagline,
                        character_versions.c.persona,
                        character_versions.c.payload_hash,
                    )
                    .select_from(
                        release_characters.join(
                            characters,
                            characters.c.character_uid == release_characters.c.character_uid,
                        ).join(
                            character_versions,
                            sa.and_(
                                character_versions.c.id
                                == release_characters.c.character_version_id,
                                character_versions.c.character_uid
                                == release_characters.c.character_uid,
                                character_versions.c.display_order
                                == release_characters.c.display_order,
                            ),
                        )
                    )
                    .where(release_characters.c.release_id == release_id)
                )
            )
            .mappings()
            .all()
        )
        aggregate_rows: list[list[object]] = []
        membership_rows: list[list[object]] = []
        for row in character_rows:
            actual_payload_hash = canonical_digest(
                {
                    "characterUid": str(row["character_uid"]),
                    "characterSlug": row["slug"],
                    "name": row["name"],
                    "tagline": row["tagline"],
                    "displayOrder": row["display_order"],
                    "persona": row["persona"],
                }
            )
            if actual_payload_hash != row["payload_hash"]:
                raise ImportContentVerificationFailed("Content character payload is inconsistent")
            aggregate_rows.append(
                [
                    "character",
                    str(row["character_uid"]),
                    row["revision"],
                    row["payload_hash"],
                ]
            )
            membership_rows.append(
                [
                    "character",
                    str(row["character_uid"]),
                    row["revision"],
                    row["display_order"],
                ]
            )

        raw_chapter_count = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(release_chapters)
            .where(release_chapters.c.release_id == release_id)
        )
        chapter_rows = (
            (
                await connection.execute(
                    sa.select(
                        release_chapters.c.character_uid,
                        release_chapters.c.chapter_uid,
                        release_chapters.c.number,
                        chapter_versions.c.revision,
                        chapter_versions.c.source_chapter_revision,
                        chapter_versions.c.slug,
                        chapter_versions.c.title,
                        chapter_versions.c.goal,
                        chapter_versions.c.turn_limit,
                        chapter_versions.c.entry_stage,
                        chapter_versions.c.kernel_ready,
                        chapter_versions.c.payload,
                        chapter_versions.c.payload_hash,
                        generation_profile_versions.c.revision.label("generation_revision"),
                        generation_profile_versions.c.payload.label("generation_payload"),
                        generation_profile_versions.c.payload_hash.label("generation_payload_hash"),
                    )
                    .select_from(
                        release_chapters.join(
                            release_characters,
                            sa.and_(
                                release_characters.c.release_id == release_chapters.c.release_id,
                                release_characters.c.character_uid
                                == release_chapters.c.character_uid,
                            ),
                        )
                        .join(
                            chapters,
                            sa.and_(
                                chapters.c.chapter_uid == release_chapters.c.chapter_uid,
                                chapters.c.character_uid == release_chapters.c.character_uid,
                            ),
                        )
                        .join(
                            chapter_versions,
                            sa.and_(
                                chapter_versions.c.id == release_chapters.c.chapter_version_id,
                                chapter_versions.c.chapter_uid == release_chapters.c.chapter_uid,
                                chapter_versions.c.number == release_chapters.c.number,
                            ),
                        )
                        .join(
                            generation_profile_versions,
                            generation_profile_versions.c.id
                            == release_chapters.c.generation_profile_version_id,
                        )
                    )
                    .where(release_chapters.c.release_id == release_id)
                )
            )
            .mappings()
            .all()
        )
        generation_hashes: dict[str, str] = {}
        for row in chapter_rows:
            chapter_payload_hash = canonical_digest(
                {
                    "chapterUid": str(row["chapter_uid"]),
                    "characterUid": str(row["character_uid"]),
                    "sourceChapterRevision": row["source_chapter_revision"],
                    "chapterSlug": row["slug"],
                    "number": row["number"],
                    "title": row["title"],
                    "goal": row["goal"],
                    "turnLimit": row["turn_limit"],
                    "entryStage": row["entry_stage"],
                    "kernelReady": row["kernel_ready"],
                    "payload": row["payload"],
                }
            )
            generation_payload_hash = canonical_digest(row["generation_payload"])
            if (
                chapter_payload_hash != row["payload_hash"]
                or generation_payload_hash != row["generation_payload_hash"]
            ):
                raise ImportContentVerificationFailed("Content chapter payload is inconsistent")
            aggregate_rows.append(
                ["chapter", str(row["chapter_uid"]), row["revision"], row["payload_hash"]]
            )
            membership_rows.append(
                [
                    "chapter",
                    str(row["character_uid"]),
                    str(row["chapter_uid"]),
                    row["revision"],
                    row["generation_revision"],
                    row["number"],
                ]
            )
            previous_hash = generation_hashes.setdefault(
                row["generation_revision"], row["generation_payload_hash"]
            )
            if previous_hash != row["generation_payload_hash"]:
                raise ImportContentVerificationFailed(
                    "Content generation revision has conflicting payloads"
                )
        if raw_character_count != len(character_rows) or raw_chapter_count != len(chapter_rows):
            raise ImportContentVerificationFailed("Content HEAD projection is incomplete")
        aggregate_rows.extend(
            ["generation_profile", revision, revision, payload_hash]
            for revision, payload_hash in generation_hashes.items()
        )
        actual_manifest = canonical_digest(
            {
                "aggregates": sorted(aggregate_rows),
                "memberships": sorted(membership_rows),
            }
        )
        if actual_manifest != head["manifest_hash"]:
            raise ImportContentVerificationFailed("Content HEAD manifest is inconsistent")
        return ContentHeadSnapshot(release_id, actual_manifest)


class SqlAdminImporter:
    """Create the baseline project, workspace, ledger, and revision in one transaction."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def import_initial(
        self,
        compiled: CompiledGitAuthoring,
        ledger: AuthoringLedger,
        actor: str,
    ) -> AdminImportOutcome:
        if compiled.character_uid != ledger.character_uid:
            raise ImportAdminConflict("compiled character and platform ledger differ")
        revision = _initial_revision(compiled.documents, ledger)
        report = validate_snapshot(revision, ledger).to_dict()
        project_id = _stable_id(
            "project_git", f"{ledger.platform_character_id}:{ledger.character_uid}"
        )
        revision_id = _stable_id("revision_git", f"{project_id}:{revision.snapshot_digest}")
        ledger_body = ledger.to_json()
        workspace_documents = (
            _document("PLATFORM_LEDGER", "authoritative", ledger_body),
            *compiled.documents,
        )
        try:
            async with self.engine.begin() as connection:
                await connection.execute(
                    sa.text("SELECT pg_advisory_xact_lock(:key)"),
                    {"key": _admin_lock_key(ledger.platform_character_id)},
                )
                principal_status = await connection.scalar(
                    sa.select(principals.c.status)
                    .where(principals.c.actor_id == actor)
                    .with_for_update()
                )
                author_binding = await connection.scalar(
                    sa.select(role_bindings.c.id)
                    .where(
                        role_bindings.c.actor_id == actor,
                        role_bindings.c.role == "AUTHOR",
                        role_bindings.c.revoked_at.is_(None),
                    )
                    .with_for_update()
                )
                if principal_status != "ACTIVE" or author_binding is None:
                    raise ImportAdminConflict(
                        "import actor is not an active AUTHOR Admin principal"
                    )
                existing = (
                    (
                        await connection.execute(
                            sa.select(authoring_projects).where(
                                sa.or_(
                                    authoring_projects.c.platform_character_id
                                    == ledger.platform_character_id,
                                    authoring_projects.c.character_uid == ledger.character_uid,
                                    authoring_projects.c.id == project_id,
                                )
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
                if existing:
                    if len(existing) != 1 or not await self._is_exact_replay(
                        connection,
                        existing[0],
                        project_id=project_id,
                        revision_id=revision_id,
                        revision=revision,
                        report=report,
                        workspace_documents=workspace_documents,
                        ledger=ledger,
                        actor=actor,
                    ):
                        raise ImportAdminConflict("conflicting authoring project already exists")
                    return AdminImportOutcome(project_id, revision_id, True)
                await connection.execute(
                    pg_insert(authoring_projects).values(
                        id=project_id,
                        platform_character_id=ledger.platform_character_id,
                        character_uid=ledger.character_uid,
                        state="ACTIVE",
                        workspace_version=1,
                        latest_revision_id=None,
                        created_by=actor,
                        updated_by=actor,
                    )
                )
                await connection.execute(
                    pg_insert(authoring_documents),
                    [
                        {
                            "project_id": project_id,
                            "document_type": document.key.document_type,
                            "document_key": document.key.document_key,
                            "body": document.body,
                            "body_sha256": document.body_sha256,
                        }
                        for document in workspace_documents
                    ],
                )
                await connection.execute(
                    pg_insert(authoring_revisions).values(
                        id=revision_id,
                        project_id=project_id,
                        revision_number=1,
                        previous_revision_id=None,
                        change_type=ChangeType.INITIAL_CHARACTER.value,
                        target_key=None,
                        snapshot_digest=revision.snapshot_digest,
                        validation_state="VALIDATED",
                        validation_report=report,
                        created_by=actor,
                    )
                )
                await connection.execute(
                    pg_insert(authoring_revision_documents),
                    [
                        {
                            "id": _stable_id(
                                "revision_document_git",
                                f"{revision_id}:{document.key.document_type}:"
                                f"{document.key.document_key}",
                            ),
                            "revision_id": revision_id,
                            "document_type": document.key.document_type,
                            "document_key": document.key.document_key,
                            "body": document.body,
                            "body_sha256": document.body_sha256,
                        }
                        for document in compiled.documents
                    ],
                )
                updated = await connection.execute(
                    sa.update(authoring_projects)
                    .where(
                        authoring_projects.c.id == project_id,
                        authoring_projects.c.latest_revision_id.is_(None),
                    )
                    .values(
                        latest_revision_id=revision_id,
                        updated_by=actor,
                        updated_at=sa.func.now(),
                    )
                )
                if updated.rowcount != 1:
                    raise ImportAdminConflict("authoring project changed during import")
                await self._append_import_audit(
                    connection,
                    actor=actor,
                    project_id=project_id,
                    revision_id=revision_id,
                    snapshot_digest=revision.snapshot_digest,
                )
            return AdminImportOutcome(project_id, revision_id, False)
        except ImportAdminConflict:
            raise
        except IntegrityError:
            raise ImportAdminConflict("Admin authoring rows conflict with this import") from None

    @staticmethod
    async def _is_exact_replay(
        connection: AsyncConnection,
        project: dict[str, Any],
        *,
        project_id: str,
        revision_id: str,
        revision: AuthoringRevision,
        report: dict[str, Any],
        workspace_documents: tuple[RevisionDocument, ...],
        ledger: AuthoringLedger,
        actor: str,
    ) -> bool:
        if any(
            (
                project["id"] != project_id,
                project["platform_character_id"] != ledger.platform_character_id,
                project["character_uid"] != ledger.character_uid,
                project["state"] != "ACTIVE",
                project["workspace_version"] != 1,
                project["latest_revision_id"] != revision_id,
                project["created_by"] != actor,
                project["updated_by"] != actor,
            )
        ):
            return False
        stored_documents = (
            (
                await connection.execute(
                    sa.select(authoring_documents).where(
                        authoring_documents.c.project_id == project_id
                    )
                )
            )
            .mappings()
            .all()
        )
        expected_documents = {
            (document.key.document_type, document.key.document_key): (
                document.body,
                document.body_sha256,
            )
            for document in workspace_documents
        }
        actual_documents = {
            (row["document_type"], row["document_key"]): (
                row["body"],
                row["body_sha256"],
            )
            for row in stored_documents
        }
        if actual_documents != expected_documents:
            return False
        revisions = (
            (
                await connection.execute(
                    sa.select(authoring_revisions).where(
                        authoring_revisions.c.project_id == project_id
                    )
                )
            )
            .mappings()
            .all()
        )
        if len(revisions) != 1:
            return False
        stored_revision = revisions[0]
        if any(
            (
                stored_revision["id"] != revision_id,
                stored_revision["revision_number"] != 1,
                stored_revision["previous_revision_id"] is not None,
                stored_revision["change_type"] != ChangeType.INITIAL_CHARACTER.value,
                stored_revision["target_key"] is not None,
                stored_revision["snapshot_digest"] != revision.snapshot_digest,
                stored_revision["validation_state"] != "VALIDATED",
                stored_revision["validation_report"] != report,
                stored_revision["created_by"] != actor,
            )
        ):
            return False
        revision_documents = (
            (
                await connection.execute(
                    sa.select(authoring_revision_documents).where(
                        authoring_revision_documents.c.revision_id == revision_id
                    )
                )
            )
            .mappings()
            .all()
        )
        expected_revision_documents = {
            (
                _stable_id(
                    "revision_document_git",
                    f"{revision_id}:{document.key.document_type}:{document.key.document_key}",
                ),
                document.key.document_type,
                document.key.document_key,
            ): (document.body, document.body_sha256)
            for document in revision.documents
        }
        actual_revision_documents = {
            (row["id"], row["document_type"], row["document_key"]): (
                row["body"],
                row["body_sha256"],
            )
            for row in revision_documents
        }
        return actual_revision_documents == expected_revision_documents

    async def _append_import_audit(
        self,
        connection: AsyncConnection,
        *,
        actor: str,
        project_id: str,
        revision_id: str,
        snapshot_digest: str,
    ) -> None:
        await connection.execute(
            sa.insert(audit_events).values(
                id=f"audit_{uuid4().hex}",
                actor_id=actor,
                action="AUTHORING_IMPORT_APPLIED",
                target_type="AUTHORING_PROJECT",
                target_id=project_id,
                request_id=None,
                idempotency_key=None,
                metadata={
                    "projectId": project_id,
                    "revisionId": revision_id,
                    "snapshotDigest": snapshot_digest,
                },
            )
        )


def _stable_id(prefix: str, material: str) -> str:
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:32]}"


def _admin_lock_key(platform_character_id: int) -> int:
    material = hashlib.sha256(f"git-authoring:{platform_character_id}".encode()).digest()[:8]
    return int.from_bytes(material, "big", signed=True)


def _positive_platform_id(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "platform character ID must be a positive integer"
        ) from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("platform character ID must be a positive integer")
    return parsed


def _nonempty_actor(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("actor must be non-empty")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="import-git-authoring",
        description=(
            "Verify an explicit legacy git data tree against Content HEAD and import one "
            "canonical character into Admin authoring."
        ),
    )
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument(
        "--platform-character-id",
        type=_positive_platform_id,
        required=True,
    )
    parser.add_argument("--actor", type=_nonempty_actor, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_false",
        dest="apply",
        help="verify only (the default); write no Admin rows",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="atomically create the Admin project, documents, ledger, and initial revision",
    )
    parser.set_defaults(apply=False)
    return parser


async def _run_cli(args: argparse.Namespace) -> ImportResult:
    if not args.actor.strip():
        raise ImportAdminConflict("import actor must be non-empty")
    settings = Settings()
    engines = create_database_engines(settings)
    try:
        importer = GitAuthoringImporter(
            compiler=CanonicalGitCompiler(),
            content_reader=ReadOnlyContentHeadReader(engines.content),
            admin_importer=SqlAdminImporter(engines.admin),
            ledger_client=ApiSvcClient(
                settings.api_svc_base_url,
                settings.api_svc_admin_token,
            ),
        )
        return await importer.import_pack(
            args.data_dir,
            platform_character_id=args.platform_character_id,
            actor=args.actor,
            apply=args.apply,
        )
    finally:
        await engines.dispose()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = asyncio.run(_run_cli(args))
    except AdminApiError as error:
        print(
            f"import-git-authoring: error: {error.code}: {error.message}",
            file=sys.stderr,
        )
        return 1
    except (
        ImportAdminConflict,
        ImportCharacterNotFound,
        ImportContentVerificationFailed,
        ImportDigestMismatch,
        ImportSourceInvalid,
    ) as error:
        print(f"import-git-authoring: error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False, sort_keys=True))
    return 0


class GitAuthoringImporter:
    def __init__(
        self,
        *,
        compiler: GitCompiler,
        content_reader: ContentReader,
        admin_importer: AdminImporter,
        ledger_client: LedgerClient,
    ) -> None:
        self.compiler = compiler
        self.content_reader = content_reader
        self.admin_importer = admin_importer
        self.ledger_client = ledger_client

    async def import_pack(
        self,
        data_dir: Path,
        *,
        platform_character_id: int,
        actor: str,
        apply: bool = False,
    ) -> ImportResult:
        ledger = await self.ledger_client.get_authoring_ledger(platform_character_id)
        compiled = self.compiler.compile(data_dir, ledger)
        if apply:
            async with self.content_reader.locked_verified_head() as head:
                self._require_matching_manifest(compiled, head)
                refreshed_ledger = await self.ledger_client.get_authoring_ledger(
                    platform_character_id
                )
                if (
                    refreshed_ledger.platform_character_id != ledger.platform_character_id
                    or refreshed_ledger.character_uid != ledger.character_uid
                    or canonical_digest(refreshed_ledger.to_json())
                    != canonical_digest(ledger.to_json())
                ):
                    raise ImportAdminConflict("authoritative platform ledger changed during import")
                outcome = await self.admin_importer.import_initial(compiled, ledger, actor)
                return ImportResult(
                    mode="APPLIED",
                    release_id=head.release_id,
                    manifest_hash=head.manifest_hash,
                    project_id=outcome.project_id,
                    revision_id=outcome.revision_id,
                    document_count=len(compiled.documents),
                    replayed=outcome.replayed,
                )
        head = await self.content_reader.verified_head()
        self._require_matching_manifest(compiled, head)
        return ImportResult(
            mode="DRY_RUN",
            release_id=head.release_id,
            manifest_hash=head.manifest_hash,
            project_id=None,
            revision_id=None,
            document_count=len(compiled.documents),
            replayed=False,
        )

    @staticmethod
    def _require_matching_manifest(
        compiled: CompiledGitAuthoring,
        head: ContentHeadSnapshot,
    ) -> None:
        if compiled.manifest_hash != head.manifest_hash:
            raise ImportDigestMismatch(compiled.manifest_hash, head.manifest_hash)


__all__ = [
    "AdminImportOutcome",
    "CanonicalGitCompiler",
    "CompiledGitAuthoring",
    "ContentHeadSnapshot",
    "GitAuthoringImporter",
    "ImportCharacterNotFound",
    "ImportAdminConflict",
    "ImportContentVerificationFailed",
    "ImportDigestMismatch",
    "ImportResult",
    "ImportSourceInvalid",
    "ReadOnlyContentHeadReader",
    "SqlAdminImporter",
    "build_parser",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())

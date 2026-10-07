"""Immutable authoring revision snapshots and deterministic change scopes."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringDocument,
    AuthoringDocumentInvalid,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    AuthoringRevisionNotFound,
    DocumentKey,
    PlatformLedgerMismatch,
)

PERSONA_KEY = DocumentKey("PERSONA", "character")
QUEST_KEY = DocumentKey("QUEST", "main")
CHAPTER_DOCUMENT_TYPES = frozenset(
    {
        "CHAPTER_ASSET",
        "CHAPTER_DEFINITION",
        "GENERATION_PROFILE",
        "RELATIONSHIP_PROFILE",
        "SPLIT_PROMPT_BUNDLE",
    }
)
REQUIRED_CHAPTER_DOCUMENT_TYPES = frozenset(
    {"CHAPTER_ASSET", "CHAPTER_DEFINITION", "RELATIONSHIP_PROFILE"}
)
_PUBLIC_DOCUMENT_TYPES = CHAPTER_DOCUMENT_TYPES | {"PERSONA", "QUEST"}


class ChangeType(StrEnum):
    INITIAL_CHARACTER = "INITIAL_CHARACTER"
    CHARACTER_REVISION = "CHARACTER_REVISION"
    CHAPTER_REVISION = "CHAPTER_REVISION"
    QUEST_REVISION = "QUEST_REVISION"


class CharacterPackInvalid(AdminApiError):
    def __init__(self, document: str = "pack") -> None:
        super().__init__(
            "CHARACTER_PACK_INVALID",
            "캐릭터 팩이 올바르지 않습니다.",
            False,
            {"document": document},
            422,
        )


class AuthoringNoChanges(AdminApiError):
    def __init__(self) -> None:
        super().__init__("AUTHORING_NO_CHANGES", "변경된 작성 내용이 없습니다.", False, {}, 409)


@dataclass(frozen=True, slots=True)
class ChangeScope:
    kind: ChangeType
    character_changed: bool
    chapter_uids: tuple[uuid.UUID, ...]
    quest_changed: bool


@dataclass(frozen=True, slots=True)
class RevisionDocument:
    key: DocumentKey
    body: dict[str, Any]
    body_sha256: str


@dataclass(frozen=True, slots=True)
class AuthoringRevision:
    id: str
    project_id: str
    revision_number: int
    previous_revision_id: str | None
    change_type: ChangeType
    target_key: str | None
    snapshot_digest: str
    validation_state: str
    validation_report: dict[str, Any] | None
    created_by: str
    documents: tuple[RevisionDocument, ...]
    scope: ChangeScope


@dataclass(frozen=True, slots=True)
class DocumentDigestDiff:
    key: DocumentKey
    before_sha256: str | None
    after_sha256: str | None


@dataclass(frozen=True, slots=True)
class RevisionDiff:
    previous_revision_id: str | None
    added: tuple[DocumentKey, ...]
    changed: tuple[DocumentKey, ...]
    removed: tuple[DocumentKey, ...]
    scope: ChangeScope
    digest_changes: tuple[DocumentDigestDiff, ...] = ()


class RevisionRepository(Protocol):
    async def get_project(self, project_id: str) -> AuthoringProject | None: ...

    async def create_revision(
        self,
        project_id: str,
        intent: ChangeType,
        target_key: str | None,
        ledger: AuthoringLedger,
        created_by: str,
    ) -> AuthoringRevision: ...

    async def get_revision(self, revision_id: str) -> AuthoringRevision | None: ...


class LedgerClient(Protocol):
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger: ...


class RevisionService:
    def __init__(self, repository: RevisionRepository, api_svc: LedgerClient) -> None:
        self.repository = repository
        self.api_svc = api_svc

    async def create_revision(
        self,
        project_id: str,
        intent: ChangeType,
        target_key: str | None,
        actor: AdminPrincipal | str,
    ) -> AuthoringRevision:
        project = await _call_dependency(self.repository.get_project(project_id))
        if project is None:
            raise AuthoringProjectNotFound()
        ledger = await _call_dependency(
            self.api_svc.get_authoring_ledger(project.platform_character_id)
        )
        _ensure_ledger_identity(project, ledger)
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        return await _call_dependency(
            self.repository.create_revision(project_id, intent, target_key, ledger, actor_id)
        )

    async def get_revision(self, revision_id: str) -> AuthoringRevision:
        revision = await _call_dependency(self.repository.get_revision(revision_id))
        if revision is None:
            raise AuthoringRevisionNotFound()
        return revision

    async def diff_revision(self, revision_id: str) -> RevisionDiff:
        revision = await self.get_revision(revision_id)
        previous = None
        if revision.previous_revision_id is not None:
            previous = await self.get_revision(revision.previous_revision_id)
        return calculate_diff(
            revision.documents,
            None if previous is None else previous.documents,
            revision.scope,
            previous_revision_id=revision.previous_revision_id,
        )


async def _call_dependency[T](operation) -> T:
    try:
        return await operation
    except AdminApiError:
        raise
    except Exception:
        raise AdminDependencyUnavailable() from None


def build_revision(
    *,
    project: AuthoringProject,
    documents: tuple[AuthoringDocument, ...],
    previous_revision: AuthoringRevision | None,
    intent: ChangeType,
    target_key: str | None,
    ledger: AuthoringLedger,
    created_by: str,
    revision_number: int,
    revision_id: str,
) -> AuthoringRevision:
    _ensure_ledger_identity(project, ledger)
    snapshot = _canonical_snapshot(documents, ledger)
    previous_documents = None if previous_revision is None else previous_revision.documents
    if previous_revision is None:
        if intent is not ChangeType.INITIAL_CHARACTER:
            raise AuthoringDocumentInvalid("revision", "changeType")
        if target_key is not None:
            raise AuthoringDocumentInvalid("revision", "targetKey")
        scope = ChangeScope(
            ChangeType.INITIAL_CHARACTER,
            True,
            _sorted_uids(slot.chapter_uid for slot in ledger.chapter_slots),
            True,
        )
    else:
        provisional = _diff_documents(snapshot, previous_documents)
        if not provisional:
            raise AuthoringNoChanges()
        scope = _calculate_scope(
            provisional,
            ledger,
            current=snapshot,
            previous=previous_documents,
            all_chapter_uids=_all_chapter_uids(snapshot),
        )
        _ensure_requested_scope(intent, target_key, scope)
    digest = snapshot_digest(snapshot)
    return AuthoringRevision(
        id=revision_id,
        project_id=project.id,
        revision_number=revision_number,
        previous_revision_id=None if previous_revision is None else previous_revision.id,
        change_type=intent,
        target_key=target_key,
        snapshot_digest=digest,
        validation_state="PENDING",
        validation_report=None,
        created_by=created_by,
        documents=snapshot,
        scope=scope,
    )


def calculate_diff(
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
    scope: ChangeScope,
    *,
    previous_revision_id: str | None = None,
) -> RevisionDiff:
    changes = _diff_documents(current, previous)
    added = tuple(change.key for change in changes if change.before_sha256 is None)
    changed = tuple(
        change.key
        for change in changes
        if change.before_sha256 is not None and change.after_sha256 is not None
    )
    removed = tuple(change.key for change in changes if change.after_sha256 is None)
    return RevisionDiff(
        previous_revision_id=previous_revision_id,
        added=added,
        changed=changed,
        removed=removed,
        scope=scope,
        digest_changes=changes,
    )


def calculate_scope(
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
    *,
    change_type: ChangeType,
) -> ChangeScope:
    if change_type is ChangeType.INITIAL_CHARACTER:
        return ChangeScope(
            ChangeType.INITIAL_CHARACTER,
            True,
            _all_chapter_uids(current),
            True,
        )
    changes = _diff_documents(current, previous)
    if not changes:
        raise AuthoringNoChanges()
    return _calculate_scope(
        changes,
        None,
        current=current,
        previous=previous,
        all_chapter_uids=_all_chapter_uids(current),
    )


def snapshot_digest(documents: tuple[RevisionDocument, ...]) -> str:
    value = [
        [document.key.document_type, document.key.document_key, document.body_sha256]
        for document in documents
    ]
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _canonical_snapshot(
    documents: tuple[AuthoringDocument, ...], ledger: AuthoringLedger
) -> tuple[RevisionDocument, ...]:
    authored = tuple(
        RevisionDocument(document.key, deepcopy(document.body), _body_digest(document))
        for document in documents
        if document.key != DocumentKey("PLATFORM_LEDGER", "authoritative")
    )
    ordered = tuple(sorted(authored, key=lambda item: _key_sort(item.key)))
    _validate_structural_closure(ordered, ledger)
    return ordered


def _body_digest(document: AuthoringDocument) -> str:
    try:
        canonical = json.dumps(
            document.body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        raise CharacterPackInvalid(document.key.document_type) from None
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_structural_closure(
    documents: tuple[RevisionDocument, ...], ledger: AuthoringLedger
) -> None:
    keys = {document.key for document in documents}
    if len(keys) != len(documents):
        raise CharacterPackInvalid("document")
    if PERSONA_KEY not in keys:
        raise CharacterPackInvalid("PERSONA")
    if QUEST_KEY not in keys:
        raise CharacterPackInvalid("QUEST")
    ledger_uids = {slot.chapter_uid for slot in ledger.chapter_slots}
    coverage = {
        chapter_uid: {document_type: 0 for document_type in REQUIRED_CHAPTER_DOCUMENT_TYPES}
        for chapter_uid in ledger_uids
    }
    for document in documents:
        key = document.key
        if key.document_type not in _PUBLIC_DOCUMENT_TYPES:
            raise CharacterPackInvalid(key.document_type)
        if key.document_type == "PERSONA":
            if key != PERSONA_KEY:
                raise CharacterPackInvalid("PERSONA")
            continue
        if key.document_type == "QUEST":
            if key != QUEST_KEY:
                raise CharacterPackInvalid("QUEST")
            continue
        chapter_uid = _chapter_uid(key)
        if chapter_uid not in ledger_uids:
            raise PlatformLedgerMismatch()
        if key.document_type in REQUIRED_CHAPTER_DOCUMENT_TYPES:
            coverage[chapter_uid][key.document_type] += 1
    if any(
        chapter_counts["CHAPTER_DEFINITION"] != 1
        or chapter_counts["RELATIONSHIP_PROFILE"] != 1
        or chapter_counts["CHAPTER_ASSET"] < 1
        for chapter_counts in coverage.values()
    ):
        raise CharacterPackInvalid("chapter")


def _chapter_uid(key: DocumentKey) -> uuid.UUID:
    raw_uid, separator, background_key = key.document_key.partition(":")
    if key.document_type == "CHAPTER_ASSET":
        if not separator or not background_key:
            raise CharacterPackInvalid(key.document_type)
    elif separator:
        raise CharacterPackInvalid(key.document_type)
    try:
        value = uuid.UUID(raw_uid)
    except ValueError:
        raise CharacterPackInvalid(key.document_type) from None
    if str(value) != raw_uid:
        raise CharacterPackInvalid(key.document_type)
    return value


def _diff_documents(
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
) -> tuple[DocumentDigestDiff, ...]:
    current_by_key = {document.key: document.body_sha256 for document in current}
    previous_by_key = (
        {} if previous is None else {document.key: document.body_sha256 for document in previous}
    )
    changes = []
    for key in sorted(current_by_key.keys() | previous_by_key.keys(), key=_key_sort):
        before = previous_by_key.get(key)
        after = current_by_key.get(key)
        if before != after:
            changes.append(DocumentDigestDiff(key, before, after))
    return tuple(changes)


def _calculate_scope(
    changes: tuple[DocumentDigestDiff, ...],
    ledger: AuthoringLedger | None,
    *,
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
    all_chapter_uids: tuple[uuid.UUID, ...],
) -> ChangeScope:
    keys = tuple(change.key for change in changes)
    current_quest = next(item.body for item in current if item.key == QUEST_KEY)
    previous_quest = next((item.body for item in previous or () if item.key == QUEST_KEY), {})
    if current_quest.get("locale", "ko") != previous_quest.get("locale", "ko"):
        # 한 workspace는 한 언어 closure를 담는다. 언어 전환은 캐릭터와 전체
        # 챕터를 함께 snapshot하고, publisher는 해당 언어 membership만 교체한다.
        return ChangeScope(ChangeType.QUEST_REVISION, True, all_chapter_uids, True)
    character_changed = PERSONA_KEY in keys
    chapter_uids = tuple(
        sorted(
            {_chapter_uid(key) for key in keys if key.document_type in CHAPTER_DOCUMENT_TYPES},
            key=str,
        )
    )
    quest_changed = QUEST_KEY in keys and not (
        _is_persona_reference_sync(
            current,
            previous,
            character_changed=character_changed,
            chapter_uids=chapter_uids,
        )
        or _is_chapter_reference_sync(
            current,
            previous,
            character_changed=character_changed,
            chapter_uids=chapter_uids,
        )
    )
    if character_changed and (quest_changed or chapter_uids):
        raise AuthoringDocumentInvalid("revision", "changeType")
    if character_changed:
        kind = ChangeType.CHARACTER_REVISION
    elif quest_changed or len(chapter_uids) > 1:
        kind = ChangeType.QUEST_REVISION
        if quest_changed:
            chapter_uids = (
                _sorted_uids(slot.chapter_uid for slot in ledger.chapter_slots)
                if ledger is not None
                else all_chapter_uids
            )
    elif len(chapter_uids) == 1:
        kind = ChangeType.CHAPTER_REVISION
    else:
        raise AuthoringDocumentInvalid("revision", "changeType")
    return ChangeScope(kind, character_changed, chapter_uids, quest_changed)


def _is_persona_reference_sync(
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
    *,
    character_changed: bool,
    chapter_uids: tuple[uuid.UUID, ...],
) -> bool:
    if not character_changed or chapter_uids or previous is None:
        return False
    current_by_key = {document.key: document.body for document in current}
    previous_by_key = {document.key: document.body for document in previous}
    try:
        current_quest = current_by_key[QUEST_KEY]
        previous_quest = previous_by_key[QUEST_KEY]
        current_persona = current_by_key[PERSONA_KEY]
        previous_persona = previous_by_key[PERSONA_KEY]
    except KeyError:
        return False
    current_reference = current_quest.get("personaRevision")
    previous_reference = previous_quest.get("personaRevision")
    if (
        not isinstance(current_reference, str)
        or not isinstance(previous_reference, str)
        or current_reference == previous_reference
        or _revision_reference(current_persona, "revision", "personaRevision") != current_reference
        or _revision_reference(previous_persona, "revision", "personaRevision")
        != previous_reference
    ):
        return False
    reference_only_quest = deepcopy(previous_quest)
    reference_only_quest["personaRevision"] = current_reference
    return _same_json_value(reference_only_quest, current_quest)


def _is_chapter_reference_sync(
    current: tuple[RevisionDocument, ...],
    previous: tuple[RevisionDocument, ...] | None,
    *,
    character_changed: bool,
    chapter_uids: tuple[uuid.UUID, ...],
) -> bool:
    if character_changed or len(chapter_uids) != 1 or previous is None:
        return False
    current_by_key = {document.key: document.body for document in current}
    previous_by_key = {document.key: document.body for document in previous}
    try:
        current_quest = current_by_key[QUEST_KEY]
        previous_quest = previous_by_key[QUEST_KEY]
    except KeyError:
        return False
    if not _same_json_value(
        {key: value for key, value in current_quest.items() if key != "chapters"},
        {key: value for key, value in previous_quest.items() if key != "chapters"},
    ):
        return False
    current_bindings = current_quest.get("chapters")
    previous_bindings = previous_quest.get("chapters")
    if (
        not isinstance(current_bindings, list)
        or not isinstance(previous_bindings, list)
        or len(current_bindings) != len(previous_bindings)
    ):
        return False

    target_uid = chapter_uids[0]
    changed_reference = False
    reference_documents = {
        "chapterRevision": ("CHAPTER_DEFINITION", ("chapterRevision", "revision")),
        "profileRevision": ("RELATIONSHIP_PROFILE", ("revision", "profileRevision")),
    }
    for current_binding, previous_binding in zip(current_bindings, previous_bindings, strict=True):
        if not isinstance(current_binding, dict) or not isinstance(previous_binding, dict):
            return False
        if not _same_json_value(
            {
                key: value
                for key, value in current_binding.items()
                if key not in reference_documents
            },
            {
                key: value
                for key, value in previous_binding.items()
                if key not in reference_documents
            },
        ):
            return False
        binding_uid = current_binding.get("chapterUid")
        for field, (document_type, revision_fields) in reference_documents.items():
            current_reference = current_binding.get(field)
            previous_reference = previous_binding.get(field)
            if current_reference == previous_reference:
                continue
            if (
                binding_uid != str(target_uid)
                or not isinstance(current_reference, str)
                or not isinstance(previous_reference, str)
            ):
                return False
            document_key = DocumentKey(document_type, str(target_uid))
            current_document = current_by_key.get(document_key)
            previous_document = previous_by_key.get(document_key)
            if (
                current_document is None
                or previous_document is None
                or _revision_reference(current_document, *revision_fields) != current_reference
                or _revision_reference(previous_document, *revision_fields) != previous_reference
            ):
                return False
            changed_reference = True
    return changed_reference


def _revision_reference(body: dict[str, Any], *fields: str) -> str | None:
    for field in fields:
        value = body.get(field)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _same_json_value(left: object, right: object) -> bool:
    try:
        return json.dumps(
            left,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ) == json.dumps(
            right,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        return False


def _ensure_requested_scope(intent: ChangeType, target_key: str | None, scope: ChangeScope) -> None:
    expected_target = None
    if scope.kind is ChangeType.CHAPTER_REVISION:
        expected_target = str(scope.chapter_uids[0])
    elif scope.kind is ChangeType.QUEST_REVISION:
        expected_target = "main"
    if intent is not scope.kind:
        raise AuthoringDocumentInvalid("revision", "changeType")
    if target_key != expected_target:
        raise AuthoringDocumentInvalid("revision", "targetKey")


def _ensure_ledger_identity(project: AuthoringProject, ledger: AuthoringLedger) -> None:
    chapter_uids = [slot.chapter_uid for slot in ledger.chapter_slots]
    expected_numbers = list(range(1, len(ledger.chapter_slots) + 1))
    if (
        ledger.platform_character_id != project.platform_character_id
        or ledger.character_uid != project.character_uid
        or not ledger.chapter_slots
        or len(chapter_uids) != len(set(chapter_uids))
        or [slot.number for slot in ledger.chapter_slots] != expected_numbers
        or any(
            slot.mode != ("CHAPTER" if slot.turn_limit is not None else "FREE_CHAT")
            for slot in ledger.chapter_slots
        )
    ):
        raise PlatformLedgerMismatch()


def _key_sort(key: DocumentKey) -> tuple[str, str]:
    return key.document_type, key.document_key


def _all_chapter_uids(
    documents: tuple[RevisionDocument, ...],
) -> tuple[uuid.UUID, ...]:
    return _sorted_uids(
        _chapter_uid(document.key)
        for document in documents
        if document.key.document_type in CHAPTER_DOCUMENT_TYPES
    )


def _sorted_uids(values: Iterable[uuid.UUID]) -> tuple[uuid.UUID, ...]:
    return tuple(sorted(set(values), key=str))


__all__ = [
    "AuthoringNoChanges",
    "AuthoringRevision",
    "CHAPTER_DOCUMENT_TYPES",
    "ChangeScope",
    "ChangeType",
    "CharacterPackInvalid",
    "DocumentDigestDiff",
    "RevisionDiff",
    "RevisionDocument",
    "RevisionService",
    "build_revision",
    "calculate_diff",
    "calculate_scope",
    "snapshot_digest",
]

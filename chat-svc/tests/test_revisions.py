from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlalchemy as sa

from app.api.auth import AdminPrincipal
from app.db.repository import SqlAuthoringRepository
from app.domain.authoring import (
    AuthoringDocument,
    AuthoringDocumentInvalid,
    AuthoringLedger,
    AuthoringProject,
    ChapterSlot,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.revisions import (
    AuthoringNoChanges,
    ChangeType,
    CharacterPackInvalid,
    RevisionService,
)

AUTHOR = AdminPrincipal("author-1", frozenset({"AUTHOR"}))
CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UID = uuid.UUID("ecbb5d14-7ed0-4e84-bc87-a80c39442a61")
SECOND_CHAPTER_UID = uuid.UUID("77075fba-090f-4598-8682-f8f9bb50dcdb")


class FakeApiSvc:
    def __init__(self) -> None:
        self.ledger = AuthoringLedger(
            42,
            CHARACTER_UID,
            False,
            False,
            (ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),),
        )

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        return self.ledger


class FakeRepository:
    def __init__(self, documents: tuple[AuthoringDocument, ...]) -> None:
        ledger = AuthoringLedger(
            42,
            CHARACTER_UID,
            False,
            False,
            (ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),),
        )
        self.project = AuthoringProject(
            "project-1", 42, CHARACTER_UID, "ACTIVE", 1, None, "author-1", ledger
        )
        self.documents = documents
        self.revisions = {}
        self.approved_revision_id = None

    async def get_project(self, project_id: str):
        return self.project if project_id == self.project.id else None

    async def create_revision(self, project_id, intent, target_key, ledger, created_by):
        from app.services.revisions import build_revision

        previous = (
            self.revisions[self.approved_revision_id]
            if self.approved_revision_id is not None
            else None
        )
        revision = build_revision(
            project=self.project,
            documents=self.documents,
            previous_revision=previous,
            intent=intent,
            target_key=target_key,
            ledger=ledger,
            created_by=created_by,
            revision_number=len(self.revisions) + 1,
            revision_id=f"revision-{len(self.revisions) + 1}",
        )
        self.revisions[revision.id] = revision
        self.project = replace(self.project, latest_revision_id=revision.id)
        return revision

    async def get_revision(self, revision_id: str):
        return self.revisions.get(revision_id)


def document(document_type: str, document_key: str, digest: str) -> AuthoringDocument:
    return AuthoringDocument(
        "project-1",
        DocumentKey(document_type, document_key),
        {"value": digest},
        digest * 64,
    )


def expected_body_digest(value: str) -> str:
    canonical = json.dumps(
        {"value": value}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def complete_documents() -> tuple[AuthoringDocument, ...]:
    return (
        document("PERSONA", "character", "a"),
        document("QUEST", "main", "b"),
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "c"),
        document("RELATIONSHIP_PROFILE", str(CHAPTER_UID), "d"),
        document("CHAPTER_ASSET", f"{CHAPTER_UID}:cafe", "e"),
    )


@pytest.mark.asyncio
async def test_initial_revision_requires_full_pack():
    repository = FakeRepository((document("PERSONA", "character", "a"),))
    service = RevisionService(repository, FakeApiSvc())

    with pytest.raises(CharacterPackInvalid):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_chapter_revision_rejects_unscoped_change():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        document("QUEST", "main", "b"),
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "g"),
        document("RELATIONSHIP_PROFILE", str(CHAPTER_UID), "d"),
        document("CHAPTER_ASSET", f"{CHAPTER_UID}:cafe", "e"),
    )

    with pytest.raises(AuthoringDocumentInvalid):
        await service.create_revision(
            repository.project.id,
            ChangeType.CHAPTER_REVISION,
            str(CHAPTER_UID),
            AUTHOR,
        )


@pytest.mark.asyncio
async def test_unchanged_workspace_has_no_revision():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id

    with pytest.raises(AuthoringNoChanges):
        await service.create_revision(
            repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_revision_creation_refreshes_ledger_and_requires_new_slots():
    repository = FakeRepository(complete_documents())
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            *api_svc.ledger.chapter_slots,
            ChapterSlot(2, SECOND_CHAPTER_UID, "FREE_CHAT", "DATING", None, "second"),
        ),
    )
    service = RevisionService(repository, api_svc)

    with pytest.raises(CharacterPackInvalid):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_revision_rejects_duplicate_uids_in_refreshed_platform_ledger():
    repository = FakeRepository(complete_documents())
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            *api_svc.ledger.chapter_slots,
            ChapterSlot(2, CHAPTER_UID, "FREE_CHAT", "DATING", None, "duplicate"),
        ),
    )
    service = RevisionService(repository, api_svc)

    with pytest.raises(PlatformLedgerMismatch):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_character_revision_matches_persona_only_change():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        *complete_documents()[1:],
    )

    revision = await service.create_revision(
        repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
    )

    assert revision.previous_revision_id == initial.id
    assert revision.scope.character_changed is True
    assert revision.scope.chapter_uids == ()
    assert revision.scope.quest_changed is False


@pytest.mark.asyncio
async def test_chapter_revision_accepts_all_documents_scoped_to_one_chapter():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        *complete_documents(),
        document("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UID), "f"),
        document("GENERATION_PROFILE", str(CHAPTER_UID), "g"),
    )

    revision = await service.create_revision(
        repository.project.id,
        ChangeType.CHAPTER_REVISION,
        str(CHAPTER_UID),
        AUTHOR,
    )

    assert revision.scope.chapter_uids == (CHAPTER_UID,)
    assert revision.scope.kind is ChangeType.CHAPTER_REVISION


@pytest.mark.asyncio
async def test_quest_revision_reports_all_current_ledger_chapters_when_quest_changes():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    documents = list(complete_documents())
    documents[1] = document("QUEST", "main", "f")
    repository.documents = tuple(documents)

    revision = await service.create_revision(
        repository.project.id, ChangeType.QUEST_REVISION, "main", AUTHOR
    )

    assert revision.scope.quest_changed is True
    assert revision.scope.chapter_uids == (CHAPTER_UID,)


@pytest.mark.asyncio
async def test_diff_exposes_only_keys_and_before_after_digests():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        *complete_documents()[1:],
    )
    revision = await service.create_revision(
        repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
    )

    diff = await service.diff_revision(revision.id)

    assert diff.previous_revision_id == initial.id
    assert diff.added == ()
    assert diff.changed == (DocumentKey("PERSONA", "character"),)
    assert diff.removed == ()
    assert [(item.before_sha256, item.after_sha256) for item in diff.digest_changes] == [
        (expected_body_digest("a"), expected_body_digest("f"))
    ]


@pytest.mark.asyncio
async def test_reserved_platform_ledger_is_not_in_snapshot_or_diff():
    documents = (
        *complete_documents(),
        document("PLATFORM_LEDGER", "authoritative", "f"),
    )
    repository = FakeRepository(documents)
    service = RevisionService(repository, FakeApiSvc())

    revision = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )

    assert all(document.key.document_type != "PLATFORM_LEDGER" for document in revision.documents)


@pytest.mark.asyncio
async def test_sql_repository_locks_project_and_atomically_inserts_initial_snapshot():
    project_result = Mock()
    project_result.mappings.return_value.first.return_value = {
        "id": "project-1",
        "platform_character_id": 42,
        "character_uid": CHARACTER_UID,
        "state": "ACTIVE",
        "workspace_version": 7,
        "latest_revision_id": None,
        "created_by": "author-1",
    }
    documents_result = Mock()
    documents_result.mappings.return_value = [
        {
            "project_id": document.project_id,
            "document_type": document.key.document_type,
            "document_key": document.key.document_key,
            "body": document.body,
            "body_sha256": document.body_sha256,
        }
        for document in complete_documents()
    ]
    previous_result = Mock()
    previous_result.mappings.return_value.first.return_value = None
    number_result = Mock()
    number_result.scalar_one.return_value = 0
    connection = Mock()
    connection.execute = AsyncMock(
        side_effect=[
            project_result,
            documents_result,
            previous_result,
            number_result,
            Mock(),
            Mock(),
            Mock(),
        ]
    )
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)
    ledger = FakeApiSvc().ledger

    revision = await repository.create_revision(
        "project-1", ChangeType.INITIAL_CHARACTER, None, ledger, AUTHOR.actor_id
    )

    assert revision.revision_number == 1
    statements = [call.args[0] for call in connection.execute.await_args_list]
    dialect = sa.dialects.postgresql.dialect()
    assert "FOR UPDATE" in str(statements[0].compile(dialect=dialect))
    assert "content_drafts.state" in str(statements[2].compile(dialect=dialect))
    assert "INSERT INTO admin.authoring_revisions" in str(statements[4].compile(dialect=dialect))
    assert "INSERT INTO admin.authoring_revision_documents" in str(
        statements[5].compile(dialect=dialect)
    )
    assert "UPDATE admin.authoring_projects" in str(statements[6].compile(dialect=dialect))


def test_repository_has_no_revision_document_mutation_surface():
    assert not hasattr(SqlAuthoringRepository, "put_revision_document")
    assert not hasattr(SqlAuthoringRepository, "delete_revision_document")


@pytest.mark.asyncio
async def test_revision_recomputes_canonical_document_digest_from_body():
    documents = list(complete_documents())
    documents[0] = AuthoringDocument(
        "project-1",
        DocumentKey("PERSONA", "character"),
        {"z": 1, "a": "한글"},
        "0" * 64,
    )
    repository = FakeRepository(tuple(documents))
    service = RevisionService(repository, FakeApiSvc())

    revision = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )

    canonical = json.dumps(
        {"z": 1, "a": "한글"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    persona = next(
        item for item in revision.documents if item.key == DocumentKey("PERSONA", "character")
    )
    assert persona.body_sha256 == expected


@pytest.mark.asyncio
async def test_loaded_revision_reconstructs_actual_multi_chapter_scope():
    row_result = Mock()
    row_result.mappings.return_value.first.return_value = {
        "id": "revision-3",
        "project_id": "project-1",
        "revision_number": 3,
        "previous_revision_id": "revision-1",
        "change_type": "QUEST_REVISION",
        "target_key": "main",
        "snapshot_digest": "a" * 64,
        "validation_state": "PENDING",
        "validation_report": None,
        "created_by": "author-1",
    }
    current_documents = [
        document("PERSONA", "character", "a"),
        document("QUEST", "main", "b"),
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "changed-one"),
        document("RELATIONSHIP_PROFILE", str(CHAPTER_UID), "d"),
        document("CHAPTER_ASSET", f"{CHAPTER_UID}:cafe", "e"),
        document("CHAPTER_DEFINITION", str(SECOND_CHAPTER_UID), "changed-two"),
        document("RELATIONSHIP_PROFILE", str(SECOND_CHAPTER_UID), "g"),
        document("CHAPTER_ASSET", f"{SECOND_CHAPTER_UID}:park", "h"),
    ]
    previous_documents = [
        *current_documents[:2],
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "old-one"),
        *current_documents[3:5],
        document("CHAPTER_DEFINITION", str(SECOND_CHAPTER_UID), "old-two"),
        *current_documents[6:],
    ]

    def document_rows(items):
        return [
            {
                "document_type": item.key.document_type,
                "document_key": item.key.document_key,
                "body": item.body,
                "body_sha256": expected_body_digest(item.body["value"]),
            }
            for item in items
        ]

    current_result = Mock()
    current_result.mappings.return_value = document_rows(current_documents)
    previous_result = Mock()
    previous_result.mappings.return_value = document_rows(previous_documents)
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[row_result, current_result, previous_result])
    context = AsyncMock()
    context.__aenter__.return_value = connection
    engine = Mock()
    engine.connect.return_value = context
    repository = SqlAuthoringRepository(engine)

    revision = await repository.get_revision("revision-3")

    assert revision is not None
    assert revision.scope.kind is ChangeType.QUEST_REVISION
    assert revision.scope.quest_changed is False
    assert revision.scope.chapter_uids == tuple(sorted((CHAPTER_UID, SECOND_CHAPTER_UID), key=str))

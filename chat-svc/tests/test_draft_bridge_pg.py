from __future__ import annotations

import hashlib
import itertools
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.db.repository import SqlAuthoringRepository
from app.db.schema import (
    admin_metadata,
    audit_events,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
    idempotency_records,
    principals,
)
from app.domain.authoring import AdminDependencyUnavailable, DocumentKey
from app.services.reviews import ReviewService, request_fingerprint
from app.services.revisions import RevisionDocument, snapshot_digest
from app.services.validation import ValidationReport
from tests.pg_safety import require_destructive_test_database

NOW = datetime(2026, 9, 6, tzinfo=UTC)
AUTHOR = AdminPrincipal("author-1", frozenset({"AUTHOR"}))
OTHER_AUTHOR = AdminPrincipal("author-2", frozenset({"AUTHOR"}))
CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UIDS = tuple(
    uuid.UUID(f"{value}2222222-2222-4222-8222-222222222222") for value in range(1, 5)
)


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@pytest_asyncio.fixture
async def pg_engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    await require_destructive_test_database(database_url, engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.run_sync(admin_metadata.create_all)
        for actor in ("author-1", "author-2"):
            await connection.execute(
                sa.insert(principals).values(
                    actor_id=actor, status="ACTIVE", created_at=NOW, updated_at=NOW
                )
            )
        await connection.execute(
            sa.insert(authoring_projects).values(
                id="project-1",
                platform_character_id=42,
                character_uid=CHARACTER_UID,
                state="ACTIVE",
                workspace_version=1,
                created_by="author-1",
                updated_by="author-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        quest = {
            "schemaVersion": "character-quest-v4",
            "questRevision": "quest-r1",
            "characterUid": str(CHARACTER_UID),
        }
        persona = {"schemaVersion": "persona-v5", "revision": "persona-r1"}
        documents = (
            RevisionDocument(DocumentKey("PERSONA", "character"), persona, _digest(persona)),
            RevisionDocument(DocumentKey("QUEST", "main"), quest, _digest(quest)),
        )
        await connection.execute(
            sa.insert(authoring_revisions).values(
                id="revision-1",
                project_id="project-1",
                revision_number=1,
                change_type="INITIAL_CHARACTER",
                snapshot_digest=snapshot_digest(documents),
                validation_state="PENDING",
                created_by="author-1",
                created_at=NOW,
            )
        )
        await connection.execute(
            sa.insert(authoring_revision_documents),
            [
                {
                    "id": f"revision-document-{index}",
                    "revision_id": "revision-1",
                    "document_type": item.key.document_type,
                    "document_key": item.key.document_key,
                    "body": item.body,
                    "body_sha256": item.body_sha256,
                }
                for index, item in enumerate(documents, 1)
            ],
        )
    try:
        yield engine
    finally:
        await engine.dispose()


class _Validator:
    async def evaluate_revision(self, revision_id: str) -> ValidationReport:
        assert revision_id == "revision-1"
        return ValidationReport(
            "c" * 64,
            CHARACTER_UID,
            CHAPTER_UIDS[:3],
            CHAPTER_UIDS[3:],
            (),
            ((CHAPTER_UIDS[3], ("CAFE",)),),
        )


def _service(engine: AsyncEngine) -> ReviewService:
    ids = itertools.count(1)
    return ReviewService(
        SqlAuthoringRepository(engine),
        _Validator(),
        production=True,
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
    )


@pytest.mark.pg
@pytest.mark.asyncio
async def test_revision_to_draft_to_validate_persists_and_replays(pg_engine: AsyncEngine) -> None:
    service = _service(pg_engine)
    created = await service.create_draft(
        "revision-1",
        "first review",
        AUTHOR,
        request_id="request-create-1",
        idempotency_key="draft-create-1",
    )
    replayed = await service.create_draft(
        "revision-1",
        "first review",
        AUTHOR,
        request_id="request-create-1",
        idempotency_key="draft-create-1",
    )
    validated = await service.validate_draft(
        created.draft.id,
        1,
        AUTHOR,
        request_id="request-validate-1",
        idempotency_key="draft-validate-1",
    )

    assert replayed == created
    assert created.draft.created_by == "author-1"
    assert created.draft.artifact_uri == "authoring-revision://revision-1"
    assert validated.draft.state.value == "VALIDATED"
    async with pg_engine.connect() as connection:
        row = (await connection.execute(sa.select(content_drafts))).mappings().one()
        actions = (await connection.execute(sa.select(audit_events.c.action))).scalars().all()
        idempotency_count = await connection.scalar(
            sa.select(sa.func.count()).select_from(idempotency_records)
        )
    assert row["authoring_revision_id"] == "revision-1"
    revision = await service.repository.get_revision("revision-1")
    assert row["artifact_sha256"] == revision.snapshot_digest
    assert actions == ["DRAFT_CREATED", "DRAFT_VALIDATED"]
    assert idempotency_count == 2


@pytest.mark.pg
@pytest.mark.asyncio
async def test_bridge_conflicts_and_invalid_revision_leave_no_success_debris(
    pg_engine: AsyncEngine,
) -> None:
    service = _service(pg_engine)
    await service.create_draft(
        "revision-1",
        None,
        AUTHOR,
        request_id="request-create-1",
        idempotency_key="draft-create-1",
    )
    with pytest.raises(AdminApiError) as duplicate:
        await service.create_draft(
            "revision-1",
            None,
            AUTHOR,
            request_id="request-create-2",
            idempotency_key="draft-create-2",
        )
    with pytest.raises(AdminApiError) as wrong_author:
        await service.create_draft(
            "revision-1",
            None,
            OTHER_AUTHOR,
            request_id="request-create-3",
            idempotency_key="draft-create-3",
        )
    with pytest.raises(AdminApiError) as missing:
        await service.create_draft(
            "revision-missing",
            None,
            AUTHOR,
            request_id="request-create-4",
            idempotency_key="draft-create-4",
        )

    assert duplicate.value.code == "DRAFT_STATE_CONFLICT"
    assert wrong_author.value.code == "ADMIN_FORBIDDEN"
    assert missing.value.code == "AUTHORING_REVISION_NOT_FOUND"
    async with pg_engine.connect() as connection:
        assert await connection.scalar(sa.select(sa.func.count()).select_from(content_drafts)) == 1
        assert await connection.scalar(sa.select(sa.func.count()).select_from(audit_events)) == 1
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(idempotency_records))
            == 1
        )


@pytest.mark.pg
@pytest.mark.asyncio
async def test_transient_validation_dependency_failure_releases_claim_then_same_key_succeeds(
    pg_engine: AsyncEngine,
) -> None:
    class FlakyValidator(_Validator):
        calls = 0

        async def evaluate_revision(self, revision_id: str) -> ValidationReport:
            self.calls += 1
            if self.calls == 1:
                raise AdminDependencyUnavailable()
            return await super().evaluate_revision(revision_id)

    ids = itertools.count(1)
    validator = FlakyValidator()
    service = ReviewService(
        SqlAuthoringRepository(pg_engine),
        validator,
        production=True,
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
    )
    created = await service.create_draft(
        "revision-1",
        None,
        AUTHOR,
        request_id="request-create-transient",
        idempotency_key="draft-create-transient",
    )

    with pytest.raises(AdminDependencyUnavailable):
        await service.validate_draft(
            created.draft.id,
            1,
            AUTHOR,
            request_id="request-validate-transient",
            idempotency_key="draft-validate-transient",
        )

    async with pg_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(idempotency_records))
            == 1
        )
        assert (
            await connection.scalar(
                sa.select(authoring_revisions.c.validation_state).where(
                    authoring_revisions.c.id == "revision-1"
                )
            )
            == "PENDING"
        )
        assert (await connection.execute(sa.select(audit_events.c.action))).scalars().all() == [
            "DRAFT_CREATED"
        ]

    validated = await service.validate_draft(
        created.draft.id,
        1,
        AUTHOR,
        request_id="request-validate-transient",
        idempotency_key="draft-validate-transient",
    )

    assert validated.draft.state.value == "VALIDATED"
    assert validator.calls == 2


@pytest.mark.pg
@pytest.mark.asyncio
async def test_exact_validation_claim_cleanup_cannot_delete_concurrent_winner(
    pg_engine: AsyncEngine,
) -> None:
    request_hash = request_fingerprint(
        "VALIDATE_DRAFT",
        AUTHOR.actor_id,
        "draft-concurrent",
        {"expectedDraftVersion": 1},
    )
    async with pg_engine.begin() as connection:
        await connection.execute(
            sa.insert(idempotency_records).values(
                id="idem-concurrent-winner",
                actor_id=AUTHOR.actor_id,
                operation="VALIDATE_DRAFT",
                idempotency_key="validate-concurrent",
                request_hash=request_hash,
                state="IN_PROGRESS",
                created_at=NOW,
            )
        )

    await SqlAuthoringRepository(pg_engine).release_draft_validation_claim(
        claim_id="idem-stale-loser",
        actor_id=AUTHOR.actor_id,
        idempotency_key="validate-concurrent",
        request_hash=request_hash,
    )

    async with pg_engine.connect() as connection:
        assert (
            await connection.scalar(
                sa.select(idempotency_records.c.id).where(
                    idempotency_records.c.id == "idem-concurrent-winner"
                )
            )
            == "idem-concurrent-winner"
        )

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.repository import SqlAuthoringRepository
from app.db.schema import (
    admin_metadata,
    audit_events,
    authoring_documents,
    authoring_projects,
    principals,
)
from app.domain.authoring import AdminDependencyUnavailable, AuthoringDocument, DocumentKey
from app.services.revisions import ChangeType
from tests.pg_safety import require_destructive_test_database
from tests.test_pack_validation import ledger, revision_documents

AUTHOR = "author-1"
MODIFIER = "author-2"


@pytest_asyncio.fixture
async def admin_engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    await require_destructive_test_database(database_url, engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("CREATE SCHEMA IF NOT EXISTS admin"))
        await connection.run_sync(admin_metadata.drop_all)
        await connection.run_sync(admin_metadata.create_all)
        await connection.execute(
            sa.insert(principals),
            [
                {"actor_id": AUTHOR, "status": "ACTIVE"},
                {"actor_id": MODIFIER, "status": "ACTIVE"},
            ],
        )
    try:
        yield engine
    finally:
        tables = ", ".join(
            f'"{table.schema}"."{table.name}"' for table in admin_metadata.sorted_tables
        )
        async with engine.begin() as connection:
            await connection.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
        await engine.dispose()


@pytest.mark.pg
@pytest.mark.asyncio
async def test_authoring_mutations_commit_modifier_and_audit_atomically_without_cas_debris(
    admin_engine: AsyncEngine,
) -> None:
    repository = SqlAuthoringRepository(admin_engine)
    authoritative = ledger()
    project = await repository.create_project(42, authoritative, AUTHOR)
    scratch_key = DocumentKey("PERSONA", "scratch")

    class AuditFailureRepository(SqlAuthoringRepository):
        async def _append_authoring_audit(self, *args, **kwargs):
            raise RuntimeError("audit insert failed")

    with pytest.raises(AdminDependencyUnavailable):
        await AuditFailureRepository(admin_engine).put_document(
            project.id,
            scratch_key,
            {"name": "rollback"},
            "a" * 64,
            1,
            MODIFIER,
        )

    async with admin_engine.connect() as connection:
        rolled_back = (
            await connection.execute(
                sa.select(
                    authoring_projects.c.workspace_version,
                    authoring_projects.c.updated_by,
                ).where(authoring_projects.c.id == project.id)
            )
        ).one()
        assert rolled_back == (1, AUTHOR)
        assert (
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(authoring_documents)
                .where(
                    authoring_documents.c.project_id == project.id,
                    authoring_documents.c.document_key == "scratch",
                )
            )
            == 0
        )
        assert (
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(audit_events)
                .where(audit_events.c.action == "AUTHORING_DOCUMENT_PUT")
            )
            == 0
        )

    assert (
        await repository.put_document(
            project.id, scratch_key, {"name": "committed"}, "b" * 64, 1, MODIFIER
        )
        == 2
    )
    with pytest.raises(Exception) as conflict:
        await repository.put_document(
            project.id, scratch_key, {"name": "stale"}, "c" * 64, 1, AUTHOR
        )
    assert getattr(conflict.value, "code", None) == "AUTHORING_VERSION_CONFLICT"
    assert await repository.delete_document(project.id, scratch_key, 2, MODIFIER) == 3

    documents = [
        AuthoringDocument(project.id, item.key, item.body, item.body_sha256)
        for item in revision_documents()
    ]
    assert await repository.put_bundle(project.id, documents, 3, MODIFIER) == 4
    revision = await repository.create_revision(
        project.id,
        ChangeType.INITIAL_CHARACTER,
        None,
        authoritative,
        MODIFIER,
    )

    async with admin_engine.connect() as connection:
        stored = (
            await connection.execute(
                sa.select(
                    authoring_projects.c.workspace_version,
                    authoring_projects.c.latest_revision_id,
                    authoring_projects.c.created_by,
                    authoring_projects.c.updated_by,
                ).where(authoring_projects.c.id == project.id)
            )
        ).one()
        assert stored == (4, revision.id, AUTHOR, MODIFIER)
        actions = (
            await connection.execute(
                sa.select(audit_events.c.action, audit_events.c.actor_id).order_by(
                    audit_events.c.created_at, audit_events.c.id
                )
            )
        ).all()
        assert actions == [
            ("AUTHORING_PROJECT_CREATED", AUTHOR),
            ("AUTHORING_DOCUMENT_PUT", MODIFIER),
            ("AUTHORING_DOCUMENT_DELETED", MODIFIER),
            ("AUTHORING_BUNDLE_PUT", MODIFIER),
            ("AUTHORING_REVISION_CREATED", MODIFIER),
        ]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_one_character_opens_one_authoring_project_per_content_locale(
    admin_engine: AsyncEngine,
) -> None:
    """캐릭터 × 언어마다 프로젝트 하나. 같은 언어로 다시 열면 기존 프로젝트를 돌려준다."""

    repository = SqlAuthoringRepository(admin_engine)
    authoritative = ledger()

    korean = await repository.create_project(42, authoritative, AUTHOR)
    japanese = await repository.create_project(42, authoritative, AUTHOR, locale="ja")
    korean_again = await repository.create_project(42, authoritative, AUTHOR, locale="ko")

    assert korean.locale == "ko" and japanese.locale == "ja"
    assert japanese.id != korean.id
    assert korean_again.id == korean.id
    async with admin_engine.connect() as connection:
        rows = (
            await connection.execute(
                sa.select(authoring_projects.c.locale).where(
                    authoring_projects.c.character_uid == authoritative.character_uid
                )
            )
        ).scalars()
        audit_locales = sorted(
            row["locale"]
            for row in (
                await connection.execute(
                    sa.select(audit_events.c.metadata).where(
                        audit_events.c.action == "AUTHORING_PROJECT_CREATED"
                    )
                )
            ).scalars()
        )
    assert sorted(rows) == ["ja", "ko"]
    assert audit_locales == ["ja", "ko"]

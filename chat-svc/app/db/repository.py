"""Transactional PostgreSQL repository for mutable authoring workspaces."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from functools import wraps
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.errors import AdminApiError
from app.db.review_repository import SqlDraftReviewRepositoryMixin
from app.db.schema import (
    authoring_documents,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
)
from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringBundle,
    AuthoringDocument,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    AuthoringVersionConflict,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeType,
    RevisionDocument,
    build_revision,
    calculate_scope,
)

LEDGER_DOCUMENT_TYPE = "PLATFORM_LEDGER"
LEDGER_DOCUMENT_KEY = "authoritative"


def _translate_persistence_errors(operation):
    @wraps(operation)
    async def guarded(*args, **kwargs):
        try:
            return await operation(*args, **kwargs)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    return guarded


class SqlAuthoringRepository(SqlDraftReviewRepositoryMixin):
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    @_translate_persistence_errors
    async def create_project(
        self, platform_character_id: int, ledger: AuthoringLedger, created_by: str
    ) -> AuthoringProject:
        project_id = f"project_{uuid.uuid4().hex}"
        ledger_body = ledger.to_json()
        ledger_digest = _json_digest(ledger_body)
        async with self.engine.begin() as connection:
            statement = (
                pg_insert(authoring_projects)
                .values(
                    id=project_id,
                    platform_character_id=platform_character_id,
                    character_uid=ledger.character_uid,
                    state="ACTIVE",
                    workspace_version=1,
                    created_by=created_by,
                )
                .on_conflict_do_nothing()
                .returning(*authoring_projects.c)
            )
            result = await connection.execute(statement)
            row = result.mappings().first()
            if row is not None:
                await connection.execute(
                    pg_insert(authoring_documents).values(
                        project_id=project_id,
                        document_type=LEDGER_DOCUMENT_TYPE,
                        document_key=LEDGER_DOCUMENT_KEY,
                        body=ledger_body,
                        body_sha256=ledger_digest,
                    )
                )
                return _project_from_row(row, ledger)

            existing_result = await connection.execute(
                sa.select(authoring_projects).where(
                    authoring_projects.c.platform_character_id == platform_character_id
                )
            )
            existing = existing_result.mappings().first()
            if existing is not None:
                if existing["character_uid"] != ledger.character_uid:
                    raise PlatformLedgerMismatch()
                snapshot = await self._ledger_snapshot(connection, existing["id"])
                return _project_from_row(existing, snapshot)

            uid_result = await connection.execute(
                sa.select(authoring_projects.c.id).where(
                    authoring_projects.c.character_uid == ledger.character_uid
                )
            )
            if uid_result.first() is not None:
                raise PlatformLedgerMismatch()
            raise AdminDependencyUnavailable()

    @_translate_persistence_errors
    async def list_projects(self) -> list[AuthoringProject]:
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(authoring_projects).order_by(
                    authoring_projects.c.created_at.desc(), authoring_projects.c.id.desc()
                )
            )
            return [
                _project_from_row(row, await self._ledger_snapshot(connection, row["id"]))
                for row in result.mappings()
            ]

    @_translate_persistence_errors
    async def get_project(self, project_id: str) -> AuthoringProject | None:
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(authoring_projects).where(authoring_projects.c.id == project_id)
            )
            row = result.mappings().first()
            if row is None:
                return None
            return _project_from_row(row, await self._ledger_snapshot(connection, project_id))

    @_translate_persistence_errors
    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument | None:
        if _is_ledger_key(key):
            return None
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(authoring_documents).where(
                    authoring_documents.c.project_id == project_id,
                    authoring_documents.c.document_type == key.document_type,
                    authoring_documents.c.document_key == key.document_key,
                )
            )
            row = result.mappings().first()
            return None if row is None else _document_from_row(row)

    @_translate_persistence_errors
    async def get_bundle_snapshot(self, project_id: str) -> AuthoringBundle | None:
        async with self.engine.begin() as connection:
            project_result = await connection.execute(
                sa.select(
                    authoring_projects.c.id,
                    authoring_projects.c.workspace_version,
                )
                .where(authoring_projects.c.id == project_id)
                .with_for_update(read=True)
            )
            project = project_result.mappings().first()
            if project is None:
                return None
            result = await connection.execute(
                sa.select(authoring_documents)
                .where(
                    authoring_documents.c.project_id == project_id,
                    sa.not_(
                        sa.and_(
                            authoring_documents.c.document_type == LEDGER_DOCUMENT_TYPE,
                            authoring_documents.c.document_key == LEDGER_DOCUMENT_KEY,
                        )
                    ),
                )
                .order_by(authoring_documents.c.document_type, authoring_documents.c.document_key)
            )
            return AuthoringBundle(
                project_id=project_id,
                workspace_version=project["workspace_version"],
                documents=tuple(_document_from_row(row) for row in result.mappings()),
            )

    @_translate_persistence_errors
    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict[str, Any],
        body_sha256: str,
        expected_workspace_version: int,
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version
            )
            statement = pg_insert(authoring_documents).values(
                project_id=project_id,
                document_type=key.document_type,
                document_key=key.document_key,
                body=body,
                body_sha256=body_sha256,
            )
            await connection.execute(
                statement.on_conflict_do_update(
                    index_elements=["project_id", "document_type", "document_key"],
                    set_={
                        "body": statement.excluded.body,
                        "body_sha256": statement.excluded.body_sha256,
                    },
                )
            )
            return version

    @_translate_persistence_errors
    async def delete_document(
        self, project_id: str, key: DocumentKey, expected_workspace_version: int
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version
            )
            await connection.execute(
                sa.delete(authoring_documents).where(
                    authoring_documents.c.project_id == project_id,
                    authoring_documents.c.document_type == key.document_type,
                    authoring_documents.c.document_key == key.document_key,
                )
            )
            return version

    @_translate_persistence_errors
    async def put_bundle(
        self,
        project_id: str,
        documents: list[AuthoringDocument],
        expected_workspace_version: int,
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version
            )
            await connection.execute(
                sa.delete(authoring_documents).where(
                    authoring_documents.c.project_id == project_id,
                    sa.not_(
                        sa.and_(
                            authoring_documents.c.document_type == LEDGER_DOCUMENT_TYPE,
                            authoring_documents.c.document_key == LEDGER_DOCUMENT_KEY,
                        )
                    ),
                )
            )
            if documents:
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
                        for document in documents
                    ],
                )
            return version

    @_translate_persistence_errors
    async def create_revision(
        self,
        project_id: str,
        intent: ChangeType,
        target_key: str | None,
        ledger: AuthoringLedger,
        created_by: str,
    ) -> AuthoringRevision:
        async with self.engine.begin() as connection:
            project_result = await connection.execute(
                sa.select(authoring_projects)
                .where(authoring_projects.c.id == project_id)
                .with_for_update()
            )
            project_row = project_result.mappings().first()
            if project_row is None:
                raise AuthoringProjectNotFound()

            documents_result = await connection.execute(
                sa.select(authoring_documents)
                .where(authoring_documents.c.project_id == project_id)
                .order_by(authoring_documents.c.document_type, authoring_documents.c.document_key)
            )
            documents = tuple(_document_from_row(row) for row in documents_result.mappings())

            previous_result = await connection.execute(
                sa.select(authoring_revisions)
                .join(
                    content_drafts,
                    content_drafts.c.authoring_revision_id == authoring_revisions.c.id,
                )
                .where(
                    authoring_revisions.c.project_id == project_id,
                    content_drafts.c.state == "APPROVED",
                )
                .order_by(authoring_revisions.c.revision_number.desc())
                .limit(1)
            )
            previous_row = previous_result.mappings().first()
            previous_revision = None
            if previous_row is not None:
                previous_revision = await self._revision_from_row(connection, previous_row)

            number_result = await connection.execute(
                sa.select(
                    sa.func.coalesce(sa.func.max(authoring_revisions.c.revision_number), 0)
                ).where(authoring_revisions.c.project_id == project_id)
            )
            revision_number = number_result.scalar_one() + 1
            revision_id = f"revision_{uuid.uuid4().hex}"
            revision = build_revision(
                project=_project_from_row(project_row, ledger),
                documents=documents,
                previous_revision=previous_revision,
                intent=intent,
                target_key=target_key,
                ledger=ledger,
                created_by=created_by,
                revision_number=revision_number,
                revision_id=revision_id,
            )
            await connection.execute(
                pg_insert(authoring_revisions).values(
                    id=revision.id,
                    project_id=revision.project_id,
                    revision_number=revision.revision_number,
                    previous_revision_id=revision.previous_revision_id,
                    change_type=revision.change_type.value,
                    target_key=revision.target_key,
                    snapshot_digest=revision.snapshot_digest,
                    validation_state=revision.validation_state,
                    validation_report=revision.validation_report,
                    created_by=revision.created_by,
                )
            )
            if revision.documents:
                await connection.execute(
                    pg_insert(authoring_revision_documents),
                    [
                        {
                            "id": f"revision_document_{uuid.uuid4().hex}",
                            "revision_id": revision.id,
                            "document_type": document.key.document_type,
                            "document_key": document.key.document_key,
                            "body": document.body,
                            "body_sha256": document.body_sha256,
                        }
                        for document in revision.documents
                    ],
                )
            await connection.execute(
                sa.update(authoring_projects)
                .where(authoring_projects.c.id == project_id)
                .values(latest_revision_id=revision.id, updated_at=sa.func.now())
            )
            return revision

    @_translate_persistence_errors
    async def get_revision(self, revision_id: str) -> AuthoringRevision | None:
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(authoring_revisions).where(authoring_revisions.c.id == revision_id)
            )
            row = result.mappings().first()
            if row is None:
                return None
            return await self._revision_from_row(connection, row)

    @_translate_persistence_errors
    async def set_revision_validation(
        self,
        revision_id: str,
        snapshot_digest: str,
        state: str,
        report: dict[str, Any],
    ) -> None:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                sa.update(authoring_revisions)
                .where(
                    authoring_revisions.c.id == revision_id,
                    authoring_revisions.c.snapshot_digest == snapshot_digest,
                )
                .values(validation_state=state, validation_report=report)
            )
            if result.rowcount != 1:
                raise AdminApiError(
                    "AUTHORING_REVISION_IMMUTABLE",
                    "작성 리비전은 변경할 수 없습니다.",
                    False,
                    {},
                    409,
                )

    async def _revision_from_row(
        self, connection: AsyncConnection, row: Mapping[str, Any]
    ) -> AuthoringRevision:
        documents = await self._revision_documents(connection, row["id"])
        previous_documents = None
        if row["previous_revision_id"] is not None:
            previous_documents = await self._revision_documents(
                connection, row["previous_revision_id"]
            )
        change_type = ChangeType(row["change_type"])
        scope = calculate_scope(
            documents,
            previous_documents,
            change_type=change_type,
        )
        return AuthoringRevision(
            id=row["id"],
            project_id=row["project_id"],
            revision_number=row["revision_number"],
            previous_revision_id=row["previous_revision_id"],
            change_type=change_type,
            target_key=row["target_key"],
            snapshot_digest=row["snapshot_digest"],
            validation_state=row["validation_state"],
            validation_report=row["validation_report"],
            created_by=row["created_by"],
            documents=documents,
            scope=scope,
        )

    async def _revision_documents(
        self, connection: AsyncConnection, revision_id: str
    ) -> tuple[RevisionDocument, ...]:
        documents_result = await connection.execute(
            sa.select(authoring_revision_documents)
            .where(authoring_revision_documents.c.revision_id == revision_id)
            .order_by(
                authoring_revision_documents.c.document_type,
                authoring_revision_documents.c.document_key,
            )
        )
        documents = tuple(
            RevisionDocument(
                DocumentKey(item["document_type"], item["document_key"]),
                item["body"],
                item["body_sha256"],
            )
            for item in documents_result.mappings()
        )
        return documents

    async def _increment_workspace_version(
        self, connection: AsyncConnection, project_id: str, expected_version: int
    ) -> int:
        result = await connection.execute(
            sa.update(authoring_projects)
            .where(
                authoring_projects.c.id == project_id,
                authoring_projects.c.workspace_version == expected_version,
            )
            .values(
                workspace_version=authoring_projects.c.workspace_version + 1,
                updated_at=sa.func.now(),
            )
            .returning(authoring_projects.c.workspace_version)
        )
        version = result.scalar_one_or_none()
        if version is not None:
            return version
        current = await connection.scalar(
            sa.select(authoring_projects.c.workspace_version).where(
                authoring_projects.c.id == project_id
            )
        )
        if current is None:
            raise AuthoringProjectNotFound()
        raise AuthoringVersionConflict(expected_version, current)

    async def _ledger_snapshot(
        self, connection: AsyncConnection, project_id: str
    ) -> AuthoringLedger:
        body = await connection.scalar(
            sa.select(authoring_documents.c.body).where(
                authoring_documents.c.project_id == project_id,
                authoring_documents.c.document_type == LEDGER_DOCUMENT_TYPE,
                authoring_documents.c.document_key == LEDGER_DOCUMENT_KEY,
            )
        )
        try:
            if not isinstance(body, dict):
                raise ValueError
            return AuthoringLedger.from_json(body)
        except (TypeError, ValueError):
            raise AdminDependencyUnavailable() from None


def _project_from_row(row: Mapping[str, Any], ledger: AuthoringLedger) -> AuthoringProject:
    return AuthoringProject(
        id=row["id"],
        platform_character_id=row["platform_character_id"],
        character_uid=row["character_uid"],
        state=row["state"],
        workspace_version=row["workspace_version"],
        latest_revision_id=row["latest_revision_id"],
        created_by=row["created_by"],
        ledger_snapshot=ledger,
    )


def _document_from_row(row: Mapping[str, Any]) -> AuthoringDocument:
    return AuthoringDocument(
        project_id=row["project_id"],
        key=DocumentKey(row["document_type"], row["document_key"]),
        body=row["body"],
        body_sha256=row["body_sha256"],
    )


def _is_ledger_key(key: DocumentKey) -> bool:
    return key.document_type == LEDGER_DOCUMENT_TYPE and key.document_key == LEDGER_DOCUMENT_KEY


def _json_digest(body: object) -> str:
    canonical = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["LEDGER_DOCUMENT_KEY", "LEDGER_DOCUMENT_TYPE", "SqlAuthoringRepository"]

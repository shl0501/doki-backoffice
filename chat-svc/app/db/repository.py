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
from app.db.schema import authoring_documents, authoring_projects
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


class SqlAuthoringRepository:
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


def _json_digest(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["LEDGER_DOCUMENT_KEY", "LEDGER_DOCUMENT_TYPE", "SqlAuthoringRepository"]

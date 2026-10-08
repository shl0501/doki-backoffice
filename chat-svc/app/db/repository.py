"""Transactional PostgreSQL repository for mutable authoring workspaces."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import wraps
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.db.review_repository import SqlDraftReviewRepositoryMixin
from app.db.schema import (
    audit_events,
    authoring_documents,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
    environment_promotions,
    idempotency_records,
    principals,
    role_bindings,
)
from app.domain.admin import admin_forbidden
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
from app.services.platform_sync import (
    PlatformChapterSyncResult,
    PlatformSyncAttempt,
    PlatformSyncFailed,
    PlatformSyncResult,
    PlatformSyncState,
    PlatformSyncTarget,
)
from app.services.promotions import PromotionState
from app.services.revisions import (
    AuthoringRevision,
    ChangeType,
    RevisionDocument,
    build_revision,
    calculate_scope,
    snapshot_digest,
)
from app.services.validation import ValidationReport

LEDGER_DOCUMENT_TYPE = "PLATFORM_LEDGER"
LEDGER_DOCUMENT_KEY = "authoritative"
_PLATFORM_SYNC_OPERATION = "SYNC_PLATFORM"


@dataclass(frozen=True, slots=True)
class _PlatformSyncClaim:
    promotion_id: str
    actor_id: str
    idempotency_id: str
    idempotency_key: str
    request_id: str | None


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
        self,
        platform_character_id: int,
        ledger: AuthoringLedger,
        created_by: str,
        *,
        locale: str = "ko",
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
                    locale=locale,
                    state="ACTIVE",
                    workspace_version=1,
                    created_by=created_by,
                    updated_by=created_by,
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
                await self._append_authoring_audit(
                    connection,
                    actor_id=created_by,
                    action="AUTHORING_PROJECT_CREATED",
                    target_type="AUTHORING_PROJECT",
                    target_id=project_id,
                    metadata={
                        "platformCharacterId": platform_character_id,
                        "characterUid": str(ledger.character_uid),
                        "locale": locale,
                        "workspaceVersion": 1,
                    },
                )
                return _project_from_row(row, ledger)

            existing_result = await connection.execute(
                sa.select(authoring_projects).where(
                    authoring_projects.c.platform_character_id == platform_character_id,
                    authoring_projects.c.locale == locale,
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
                    authoring_projects.c.character_uid == ledger.character_uid,
                    authoring_projects.c.locale == locale,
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
        updated_by: str,
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version, updated_by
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
            await self._append_authoring_audit(
                connection,
                actor_id=updated_by,
                action="AUTHORING_DOCUMENT_PUT",
                target_type="AUTHORING_PROJECT",
                target_id=project_id,
                metadata={
                    "documentType": key.document_type,
                    "documentKey": key.document_key,
                    "bodySha256": body_sha256,
                    "workspaceVersion": version,
                },
            )
            return version

    @_translate_persistence_errors
    async def delete_document(
        self,
        project_id: str,
        key: DocumentKey,
        expected_workspace_version: int,
        updated_by: str,
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version, updated_by
            )
            await connection.execute(
                sa.delete(authoring_documents).where(
                    authoring_documents.c.project_id == project_id,
                    authoring_documents.c.document_type == key.document_type,
                    authoring_documents.c.document_key == key.document_key,
                )
            )
            await self._append_authoring_audit(
                connection,
                actor_id=updated_by,
                action="AUTHORING_DOCUMENT_DELETED",
                target_type="AUTHORING_PROJECT",
                target_id=project_id,
                metadata={
                    "documentType": key.document_type,
                    "documentKey": key.document_key,
                    "workspaceVersion": version,
                },
            )
            return version

    @_translate_persistence_errors
    async def put_bundle(
        self,
        project_id: str,
        documents: list[AuthoringDocument],
        expected_workspace_version: int,
        updated_by: str,
    ) -> int:
        async with self.engine.begin() as connection:
            version = await self._increment_workspace_version(
                connection, project_id, expected_workspace_version, updated_by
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
            await self._append_authoring_audit(
                connection,
                actor_id=updated_by,
                action="AUTHORING_BUNDLE_PUT",
                target_type="AUTHORING_PROJECT",
                target_id=project_id,
                metadata={
                    "documentCount": len(documents),
                    "workspaceVersion": version,
                },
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
                .values(
                    latest_revision_id=revision.id,
                    updated_by=created_by,
                    updated_at=sa.func.now(),
                )
            )
            await self._append_authoring_audit(
                connection,
                actor_id=created_by,
                action="AUTHORING_REVISION_CREATED",
                target_type="AUTHORING_REVISION",
                target_id=revision.id,
                metadata={
                    "projectId": project_id,
                    "revisionNumber": revision.revision_number,
                    "changeType": revision.change_type.value,
                    "snapshotDigest": revision.snapshot_digest,
                },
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
        self,
        connection: AsyncConnection,
        project_id: str,
        expected_version: int,
        updated_by: str,
    ) -> int:
        result = await connection.execute(
            sa.update(authoring_projects)
            .where(
                authoring_projects.c.id == project_id,
                authoring_projects.c.workspace_version == expected_version,
            )
            .values(
                workspace_version=authoring_projects.c.workspace_version + 1,
                updated_by=updated_by,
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

    async def _append_authoring_audit(
        self,
        connection: AsyncConnection,
        *,
        actor_id: str,
        action: str,
        target_type: str,
        target_id: str,
        metadata: Mapping[str, Any],
    ) -> None:
        await connection.execute(
            sa.insert(audit_events).values(
                id=f"audit_{uuid.uuid4().hex}",
                actor_id=actor_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request_id=None,
                idempotency_key=None,
                metadata=dict(metadata),
            )
        )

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


class SqlPlatformSyncRepository:
    """Admin transaction owner for the independent platform-sync state machine."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._authoring = SqlAuthoringRepository(engine)

    @_translate_persistence_errors
    async def claim_platform_sync(
        self,
        *,
        promotion_id: str,
        actor: AdminPrincipal,
        idempotency_key: str,
        request_hash: str,
        idempotency_id: str,
        audit_id: str,
        request_id: str | None,
        now: datetime,
    ) -> PlatformSyncAttempt | PlatformSyncResult:
        async with self.engine.begin() as connection:
            promotion = await self._locked_promotion(connection, promotion_id)
            await self._authorize_actor(
                connection,
                actor.actor_id,
                promotion["environment"],
            )
            existing = await self._idempotency(
                connection,
                actor.actor_id,
                idempotency_key,
            )
            if existing is not None:
                return _platform_sync_or_error(existing, request_hash)
            if promotion["state"] != PromotionState.PUBLISHED.value:
                raise _sync_admin_error("PROMOTION_INTENT_CONFLICT")
            if promotion["platform_sync_state"] == PlatformSyncState.PENDING.value:
                raise _sync_admin_error("IDEMPOTENCY_IN_PROGRESS")

            if promotion["platform_sync_state"] == PlatformSyncState.SYNCED.value:
                target = await self._target_from_pinned_revision(connection, promotion)
                result = PlatformSyncResult(
                    promotion_id=promotion_id,
                    state=PlatformSyncState.SYNCED,
                    character_uid=target.character_uid,
                    synced=target.expected_synced,
                    error_code=None,
                    synced_at=promotion["platform_synced_at"],
                )
                await self._insert_completed_idempotency(
                    connection,
                    idempotency_id=idempotency_id,
                    actor_id=actor.actor_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    response=_platform_sync_response(result),
                    status_code=200,
                    promotion_id=promotion_id,
                    now=now,
                )
                return result

            inserted = (
                await connection.execute(
                    pg_insert(idempotency_records)
                    .values(
                        id=idempotency_id,
                        actor_id=actor.actor_id,
                        operation=_PLATFORM_SYNC_OPERATION,
                        idempotency_key=idempotency_key,
                        request_hash=request_hash,
                        state="IN_PROGRESS",
                        created_at=now,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[
                            idempotency_records.c.actor_id,
                            idempotency_records.c.operation,
                            idempotency_records.c.idempotency_key,
                        ]
                    )
                    .returning(idempotency_records.c.id)
                )
            ).scalar_one_or_none()
            if inserted is None:
                raced = await self._idempotency(
                    connection,
                    actor.actor_id,
                    idempotency_key,
                    for_update=True,
                )
                if raced is None:
                    raise AdminDependencyUnavailable()
                return _platform_sync_or_error(raced, request_hash)
            updated = await connection.execute(
                sa.update(environment_promotions)
                .where(
                    environment_promotions.c.id == promotion_id,
                    environment_promotions.c.state == PromotionState.PUBLISHED.value,
                    environment_promotions.c.platform_sync_state.in_(
                        [
                            PlatformSyncState.NOT_REQUESTED.value,
                            PlatformSyncState.FAILED.value,
                        ]
                    ),
                )
                .values(
                    platform_sync_state=PlatformSyncState.PENDING.value,
                    platform_sync_error_code=None,
                    platform_synced_at=None,
                )
            )
            if updated.rowcount != 1:
                raise AdminDependencyUnavailable()
            await self._audit(
                connection,
                audit_id=audit_id,
                actor_id=actor.actor_id,
                action="PLATFORM_SYNC_PENDING",
                promotion_id=promotion_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata={
                    "authoringRevisionId": promotion["authoring_revision_id"],
                    "targetReleaseId": promotion["target_release_id"],
                },
                now=now,
            )
            claim = _PlatformSyncClaim(
                promotion_id=promotion_id,
                actor_id=actor.actor_id,
                idempotency_id=idempotency_id,
                idempotency_key=idempotency_key,
                request_id=request_id,
            )
        try:
            return await self.prepare_platform_sync(claim)
        except Exception:
            failure = PlatformSyncFailed()
            await self.fail_platform_sync(claim, failure, now=now)
            raise failure from None

    @_translate_persistence_errors
    async def prepare_platform_sync(
        self,
        claim: _PlatformSyncClaim,
    ) -> PlatformSyncAttempt:
        async with self.engine.begin() as connection:
            promotion = await self._locked_promotion(connection, claim.promotion_id)
            if (
                promotion["state"] != PromotionState.PUBLISHED.value
                or promotion["platform_sync_state"] != PlatformSyncState.PENDING.value
            ):
                raise AdminDependencyUnavailable()
            target = await self._target_from_pinned_revision(connection, promotion)
        return PlatformSyncAttempt(
            promotion_id=claim.promotion_id,
            target=target,
            actor_id=claim.actor_id,
            idempotency_id=claim.idempotency_id,
            idempotency_key=claim.idempotency_key,
            request_id=claim.request_id,
        )

    @_translate_persistence_errors
    async def complete_platform_sync(
        self,
        attempt: PlatformSyncAttempt,
        response: PlatformChapterSyncResult,
        *,
        now: datetime,
    ) -> PlatformSyncResult:
        result = PlatformSyncResult(
            promotion_id=attempt.promotion_id,
            state=PlatformSyncState.SYNCED,
            character_uid=response.character_uid,
            synced=response.synced,
            error_code=None,
            synced_at=now,
        )
        async with self.engine.begin() as connection:
            promotion = await self._locked_promotion(connection, attempt.promotion_id)
            if (
                promotion["state"] != PromotionState.PUBLISHED.value
                or promotion["platform_sync_state"] != PlatformSyncState.PENDING.value
                or response.character_uid != attempt.target.character_uid
                or response.synced != attempt.target.expected_synced
            ):
                raise AdminDependencyUnavailable()
            updated = await connection.execute(
                sa.update(environment_promotions)
                .where(
                    environment_promotions.c.id == attempt.promotion_id,
                    environment_promotions.c.state == PromotionState.PUBLISHED.value,
                    environment_promotions.c.platform_sync_state == PlatformSyncState.PENDING.value,
                )
                .values(
                    platform_sync_state=PlatformSyncState.SYNCED.value,
                    platform_sync_error_code=None,
                    platform_synced_at=now,
                )
            )
            if updated.rowcount != 1:
                raise AdminDependencyUnavailable()
            await self._complete_idempotency(
                connection,
                attempt.idempotency_id,
                _platform_sync_response(result),
                status_code=200,
                promotion_id=attempt.promotion_id,
                now=now,
            )
            await self._audit(
                connection,
                audit_id=f"audit_{uuid.uuid4().hex}",
                actor_id=attempt.actor_id,
                action="PLATFORM_SYNCED",
                promotion_id=attempt.promotion_id,
                request_id=attempt.request_id,
                idempotency_key=attempt.idempotency_key,
                metadata={
                    "characterUid": str(response.character_uid),
                    "synced": response.synced,
                },
                now=now,
            )
        return result

    @_translate_persistence_errors
    async def fail_platform_sync(
        self,
        attempt: PlatformSyncAttempt | _PlatformSyncClaim,
        error: PlatformSyncFailed,
        *,
        now: datetime,
    ) -> None:
        async with self.engine.begin() as connection:
            promotion = await self._locked_promotion(connection, attempt.promotion_id)
            if promotion["state"] != PromotionState.PUBLISHED.value:
                raise AdminDependencyUnavailable()
            if promotion["platform_sync_state"] != PlatformSyncState.PENDING.value:
                return
            updated = await connection.execute(
                sa.update(environment_promotions)
                .where(
                    environment_promotions.c.id == attempt.promotion_id,
                    environment_promotions.c.state == PromotionState.PUBLISHED.value,
                    environment_promotions.c.platform_sync_state == PlatformSyncState.PENDING.value,
                )
                .values(
                    platform_sync_state=PlatformSyncState.FAILED.value,
                    platform_sync_error_code=error.code,
                    platform_synced_at=None,
                )
            )
            if updated.rowcount != 1:
                raise AdminDependencyUnavailable()
            await self._complete_idempotency(
                connection,
                attempt.idempotency_id,
                _sync_error_response(error),
                status_code=error.status_code,
                promotion_id=attempt.promotion_id,
                now=now,
            )
            await self._audit(
                connection,
                audit_id=f"audit_{uuid.uuid4().hex}",
                actor_id=attempt.actor_id,
                action="PLATFORM_SYNC_FAILED",
                promotion_id=attempt.promotion_id,
                request_id=attempt.request_id,
                idempotency_key=attempt.idempotency_key,
                metadata={"errorCode": error.code},
                now=now,
            )

    async def _target_from_pinned_revision(
        self,
        connection: AsyncConnection,
        promotion: Mapping[str, Any],
    ) -> PlatformSyncTarget:
        revision_id = promotion.get("authoring_revision_id")
        if not isinstance(revision_id, str):
            raise PlatformSyncFailed()
        revision_row = (
            (
                await connection.execute(
                    sa.select(authoring_revisions)
                    .where(authoring_revisions.c.id == revision_id)
                    .with_for_update(read=True)
                )
            )
            .mappings()
            .first()
        )
        if revision_row is None:
            raise PlatformSyncFailed()
        project = (
            (
                await connection.execute(
                    sa.select(authoring_projects)
                    .where(authoring_projects.c.id == revision_row["project_id"])
                    .with_for_update(read=True)
                )
            )
            .mappings()
            .first()
        )
        if project is None:
            raise PlatformSyncFailed()
        ledger_row = (
            (
                await connection.execute(
                    sa.select(
                        authoring_documents.c.body,
                        authoring_documents.c.body_sha256,
                    )
                    .where(
                        authoring_documents.c.project_id == project["id"],
                        authoring_documents.c.document_type == LEDGER_DOCUMENT_TYPE,
                        authoring_documents.c.document_key == LEDGER_DOCUMENT_KEY,
                    )
                    .with_for_update(read=True)
                )
            )
            .mappings()
            .first()
        )
        if ledger_row is None:
            raise PlatformSyncFailed()
        try:
            revision = await self._authoring._revision_from_row(connection, revision_row)
            report = ValidationReport.from_dict(revision.validation_report)
            ledger_body = ledger_row["body"]
            if not isinstance(ledger_body, dict):
                raise ValueError
            ledger = AuthoringLedger.from_json(ledger_body)
            quest = next(
                document.body
                for document in revision.documents
                if document.key == DocumentKey("QUEST", "main")
            )
            character_uid = uuid.UUID(quest["characterUid"])
            bindings = quest["chapters"]
            chapter_uids = tuple(uuid.UUID(item["chapterUid"]) for item in bindings)
            report_uids = report.progression_chapter_uids + report.free_chat_chapter_uids
            valid = (
                revision.validation_state == "VALIDATED"
                and snapshot_digest(revision.documents) == revision.snapshot_digest
                and all(
                    _json_digest(document.body) == document.body_sha256
                    for document in revision.documents
                )
                and not report.findings
                and report.closure_digest == promotion["closure_digest"]
                and _json_digest(ledger_body) == ledger_row["body_sha256"]
                and ledger.platform_character_id == project["platform_character_id"]
                and character_uid
                == ledger.character_uid
                == project["character_uid"]
                == report.character_uid
                and len(chapter_uids) == len(set(chapter_uids))
                and set(chapter_uids) == set(report_uids)
            )
        except (AttributeError, KeyError, StopIteration, TypeError, ValueError):
            valid = False
            bindings = ()
            character_uid = project["character_uid"]
        if not valid:
            raise PlatformSyncFailed()
        return PlatformSyncTarget(
            platform_character_id=ledger.platform_character_id,
            character_uid=ledger.character_uid,
            expected_synced=len(bindings),
        )

    @staticmethod
    async def _locked_promotion(
        connection: AsyncConnection,
        promotion_id: str,
    ) -> Mapping[str, Any]:
        row = (
            (
                await connection.execute(
                    sa.select(environment_promotions)
                    .where(environment_promotions.c.id == promotion_id)
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _sync_admin_error("PROMOTION_NOT_FOUND")
        return row

    @staticmethod
    async def _authorize_actor(
        connection: AsyncConnection,
        actor_id: str,
        environment: str,
    ) -> None:
        role = "PRODUCTION_PUBLISHER" if environment == "production" else "PROMOTER"
        status = await connection.scalar(
            sa.select(principals.c.status)
            .where(principals.c.actor_id == actor_id)
            .with_for_update()
        )
        binding = await connection.scalar(
            sa.select(role_bindings.c.id)
            .where(
                role_bindings.c.actor_id == actor_id,
                role_bindings.c.role == role,
                role_bindings.c.revoked_at.is_(None),
            )
            .with_for_update()
        )
        if status != "ACTIVE" or binding is None:
            raise admin_forbidden()

    @staticmethod
    async def _idempotency(
        connection: AsyncConnection,
        actor_id: str,
        idempotency_key: str,
        *,
        for_update: bool = False,
    ) -> Mapping[str, Any] | None:
        query = sa.select(idempotency_records).where(
            idempotency_records.c.actor_id == actor_id,
            idempotency_records.c.operation == _PLATFORM_SYNC_OPERATION,
            idempotency_records.c.idempotency_key == idempotency_key,
        )
        if for_update:
            query = query.with_for_update()
        return (await connection.execute(query)).mappings().first()

    @staticmethod
    async def _complete_idempotency(
        connection: AsyncConnection,
        idempotency_id: str,
        response: Mapping[str, Any],
        *,
        status_code: int,
        promotion_id: str,
        now: datetime,
    ) -> None:
        result = await connection.execute(
            sa.update(idempotency_records)
            .where(
                idempotency_records.c.id == idempotency_id,
                idempotency_records.c.state == "IN_PROGRESS",
            )
            .values(
                state="COMPLETED",
                status_code=status_code,
                response_body=dict(response),
                resource_type="PLATFORM_SYNC",
                resource_id=promotion_id,
                completed_at=now,
            )
        )
        if result.rowcount != 1:
            raise AdminDependencyUnavailable()

    @staticmethod
    async def _insert_completed_idempotency(
        connection: AsyncConnection,
        *,
        idempotency_id: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
        response: Mapping[str, Any],
        status_code: int,
        promotion_id: str,
        now: datetime,
    ) -> None:
        await connection.execute(
            sa.insert(idempotency_records).values(
                id=idempotency_id,
                actor_id=actor_id,
                operation=_PLATFORM_SYNC_OPERATION,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                state="COMPLETED",
                status_code=status_code,
                response_body=dict(response),
                resource_type="PLATFORM_SYNC",
                resource_id=promotion_id,
                created_at=now,
                completed_at=now,
            )
        )

    @staticmethod
    async def _audit(
        connection: AsyncConnection,
        *,
        audit_id: str,
        actor_id: str,
        action: str,
        promotion_id: str,
        request_id: str | None,
        idempotency_key: str,
        metadata: Mapping[str, Any],
        now: datetime,
    ) -> None:
        await connection.execute(
            sa.insert(audit_events).values(
                id=audit_id,
                actor_id=actor_id,
                action=action,
                target_type="PROMOTION",
                target_id=promotion_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=dict(metadata),
                created_at=now,
            )
        )


def _platform_sync_response(result: PlatformSyncResult) -> dict[str, Any]:
    return {
        "platformSync": {
            "promotion_id": result.promotion_id,
            "state": result.state.value,
            "character_uid": str(result.character_uid),
            "synced": result.synced,
            "error_code": result.error_code,
            "synced_at": None if result.synced_at is None else result.synced_at.isoformat(),
        }
    }


def _sync_error_response(error: AdminApiError) -> dict[str, Any]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": dict(error.details),
            "statusCode": error.status_code,
        }
    }


def _platform_sync_or_error(
    row: Mapping[str, Any],
    request_hash: str,
) -> PlatformSyncResult:
    if row["request_hash"] != request_hash:
        raise _sync_admin_error("IDEMPOTENCY_KEY_REUSED")
    response = row.get("response_body")
    if row["state"] != "COMPLETED" or not isinstance(response, Mapping):
        raise _sync_admin_error("IDEMPOTENCY_IN_PROGRESS")
    raw_error = response.get("error")
    if raw_error is not None:
        if not isinstance(raw_error, Mapping) or not isinstance(raw_error.get("details"), Mapping):
            raise AdminDependencyUnavailable()
        try:
            raise AdminApiError(
                str(raw_error["code"]),
                str(raw_error["message"]),
                raw_error["retryable"],
                dict(raw_error["details"]),
                int(raw_error["statusCode"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AdminDependencyUnavailable() from None
    raw = response.get("platformSync")
    if not isinstance(raw, Mapping):
        raise AdminDependencyUnavailable()
    try:
        synced_at = raw["synced_at"]
        result = PlatformSyncResult(
            promotion_id=str(raw["promotion_id"]),
            state=PlatformSyncState(str(raw["state"])),
            character_uid=uuid.UUID(str(raw["character_uid"])),
            synced=raw["synced"],
            error_code=None if raw.get("error_code") is None else str(raw["error_code"]),
            synced_at=None if synced_at is None else datetime.fromisoformat(str(synced_at)),
        )
    except (KeyError, TypeError, ValueError):
        raise AdminDependencyUnavailable() from None
    if (
        result.state is not PlatformSyncState.SYNCED
        or type(result.synced) is not int
        or result.synced < 1
        or result.error_code is not None
        or result.synced_at is None
    ):
        raise AdminDependencyUnavailable()
    return result


def _sync_admin_error(code: str) -> AdminApiError:
    values = {
        "IDEMPOTENCY_IN_PROGRESS": ("동일한 요청이 처리 중입니다.", True, 409),
        "IDEMPOTENCY_KEY_REUSED": ("멱등성 키가 다른 요청에 사용되었습니다.", False, 409),
        "PROMOTION_INTENT_CONFLICT": ("배포 요청이 충돌합니다.", False, 409),
        "PROMOTION_NOT_FOUND": ("배포 기록을 찾을 수 없습니다.", False, 404),
    }
    message, retryable, status_code = values[code]
    return AdminApiError(code, message, retryable, {}, status_code)


def _project_from_row(row: Mapping[str, Any], ledger: AuthoringLedger) -> AuthoringProject:
    return AuthoringProject(
        id=row["id"],
        platform_character_id=row["platform_character_id"],
        character_uid=row["character_uid"],
        state=row["state"],
        workspace_version=row["workspace_version"],
        latest_revision_id=row["latest_revision_id"],
        created_by=row["created_by"],
        updated_by=row["updated_by"],
        ledger_snapshot=ledger,
        locale=row["locale"],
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


__all__ = [
    "LEDGER_DOCUMENT_KEY",
    "LEDGER_DOCUMENT_TYPE",
    "SqlAuthoringRepository",
    "SqlPlatformSyncRepository",
]

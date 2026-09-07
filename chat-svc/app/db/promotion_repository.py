"""Authoritative Admin-database transactions for content promotions."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.db.repository import SqlAuthoringRepository
from app.db.schema import (
    audit_events,
    authoring_revisions,
    content_drafts,
    draft_evidence,
    draft_reviews,
    environment_promotions,
    idempotency_records,
    principals,
    role_bindings,
)
from app.domain.admin import (
    DraftEvidence,
    DraftNotFound,
    DraftStateConflict,
    DraftVersionConflict,
    EvidenceIncomplete,
    admin_forbidden,
)
from app.domain.authoring import AdminDependencyUnavailable
from app.services.promotions import (
    PromotionAttempt,
    PromotionCommand,
    PromotionNotFound,
    PromotionRecord,
    PromotionState,
    VerifyStatus,
)
from app.services.reviews import active_evidence_digest
from app.services.revisions import AuthoringRevision, CharacterPackInvalid, snapshot_digest
from app.services.validation import ValidationReport

_OPERATION = "PROMOTE_DRAFT"
_SHA256 = re.compile(r"[0-9a-f]{64}")


class SqlPromotionRepository:
    """Persist promotion intent and outcome without crossing the Content transaction."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._authoring = SqlAuthoringRepository(engine)

    async def replay_promotion(
        self,
        *,
        command: PromotionCommand,
        actor: AdminPrincipal,
        idempotency_key: str,
        request_hash: str,
    ) -> PromotionRecord | None:
        """Authenticate the principal, then replay before mutable authorization gates."""

        async with self.engine.begin() as connection:
            await self._authenticate_actor(connection, actor.actor_id)
            existing = (
                (
                    await connection.execute(
                        sa.select(idempotency_records).where(
                            idempotency_records.c.actor_id == actor.actor_id,
                            idempotency_records.c.operation == _OPERATION,
                            idempotency_records.c.idempotency_key == idempotency_key,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if existing is None:
                return None
            return _promotion_or_error(self._resolved_idempotency_response(existing, request_hash))

    async def resolve_promotion(
        self,
        *,
        command: PromotionCommand,
        actor: AdminPrincipal,
        idempotency_key: str,
        request_hash: str,
    ) -> AuthoringRevision | PromotionRecord:
        """Resolve the immutable candidate without creating durable promotion state."""

        async with self.engine.begin() as connection:
            await self._authorize_actor(connection, actor.actor_id, command.environment)
            existing = (
                (
                    await connection.execute(
                        sa.select(idempotency_records).where(
                            idempotency_records.c.actor_id == actor.actor_id,
                            idempotency_records.c.operation == _OPERATION,
                            idempotency_records.c.idempotency_key == idempotency_key,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return _promotion_or_error(
                    self._resolved_idempotency_response(existing, request_hash)
                )
            draft = await self._locked_draft(connection, command.draft_id)
            if draft["draft_version"] != command.draft_version:
                raise DraftVersionConflict(command.draft_version, draft["draft_version"])
            if (
                draft["state"] != "APPROVED"
                or draft["authoring_revision_id"] is None
                or draft["closure_digest"] is None
            ):
                raise DraftStateConflict()
            revision_row = await self._locked_revision(connection, draft["authoring_revision_id"])
            revision = await self._authoring._revision_from_row(connection, revision_row)
            self._validate_revision(revision_row, revision, draft["closure_digest"])
            return revision

    async def claim_promotion(
        self,
        *,
        command: PromotionCommand,
        actor: AdminPrincipal,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        promotion_id: str,
        idempotency_id: str,
        audit_id: str,
        authoring_revision_id: str,
        planned_manifest_hash: str,
    ) -> PromotionAttempt | PromotionRecord:
        if _SHA256.fullmatch(planned_manifest_hash) is None:
            raise _admin_error("PROMOTION_INTENT_CONFLICT")
        async with self.engine.begin() as connection:
            await self._authorize_actor(connection, actor.actor_id, command.environment)
            replay = await self._claim_idempotency(
                connection,
                actor_id=actor.actor_id,
                key=idempotency_key,
                request_hash=request_hash,
                claim_id=idempotency_id,
                now=now,
            )
            if replay is not None:
                return _promotion_or_error(replay)

            draft = await self._locked_draft(connection, command.draft_id)
            if draft["draft_version"] != command.draft_version:
                raise DraftVersionConflict(command.draft_version, draft["draft_version"])
            if (
                draft["state"] != "APPROVED"
                or draft["submitted_at"] is None
                or draft["submitted_by"] is None
                or draft["authoring_revision_id"] is None
                or draft["closure_digest"] is None
                or draft["evidence_digest"] is None
            ):
                raise DraftStateConflict()
            if draft["authoring_revision_id"] != authoring_revision_id:
                raise _admin_error("PROMOTION_INTENT_CONFLICT")

            revision_row = await self._locked_revision(connection, authoring_revision_id)
            revision = await self._authoring._revision_from_row(connection, revision_row)
            self._validate_revision(revision_row, revision, draft["closure_digest"])

            review = await self._locked_review(connection, command.draft_id, command.draft_version)
            if review is None or review["decision"] != "APPROVED":
                raise DraftStateConflict()
            if (
                review["artifact_sha256"] != draft["artifact_sha256"]
                or review["closure_digest"] != draft["closure_digest"]
                or review["evidence_digest"] != draft["evidence_digest"]
            ):
                raise _admin_error("APPROVED_FINGERPRINT_CONFLICT")
            await self._authorize_approver(connection, review["actor_id"])
            if command.environment == "production" and review["actor_id"] == actor.actor_id:
                raise admin_forbidden()

            evidence_rows = await self._locked_evidence(
                connection,
                command.draft_id,
                draft["authoring_revision_id"],
            )
            if not evidence_rows:
                raise EvidenceIncomplete()
            evidence = tuple(DraftEvidence.from_record(row) for row in evidence_rows)
            if any(_canonical_hash(item.content) != item.content_sha256 for item in evidence) or (
                active_evidence_digest(evidence) != draft["evidence_digest"]
            ):
                raise _admin_error("APPROVED_FINGERPRINT_CONFLICT")

            if command.environment == "production":
                await self._validate_source_lineage(connection, command)

            promotion_values = {
                "id": promotion_id,
                "draft_id": command.draft_id,
                "draft_version": command.draft_version,
                "environment": command.environment,
                "state": PromotionState.PENDING.value,
                "actor_id": actor.actor_id,
                "review_id": review["id"],
                "authoring_revision_id": authoring_revision_id,
                "planned_manifest_hash": planned_manifest_hash,
                "artifact_sha256": draft["artifact_sha256"],
                "closure_digest": draft["closure_digest"],
                "expected_release_id": command.expected_release_id,
                "source_environment": command.source_environment,
                "source_release_id": command.source_release_id,
                "created_at": now,
            }
            await connection.execute(sa.insert(environment_promotions).values(**promotion_values))
            await self._audit(
                connection,
                audit_id,
                actor.actor_id,
                "PROMOTION_PENDING",
                promotion_id,
                command.request_id,
                idempotency_key,
                {
                    "draftId": command.draft_id,
                    "draftVersion": command.draft_version,
                    "environment": command.environment,
                    "expectedReleaseId": command.expected_release_id,
                    "reviewId": review["id"],
                    "authoringRevisionId": authoring_revision_id,
                    "plannedManifestHash": planned_manifest_hash,
                },
                now,
            )
            record = PromotionRecord.from_record(promotion_values)
            return PromotionAttempt(record, revision, idempotency_id)

    async def finalize_promotion(
        self,
        attempt: PromotionAttempt,
        publication,
        verification,
        *,
        now: datetime,
    ) -> PromotionRecord:
        passed = (
            verification.passed
            and verification.complete
            and verification.release_id == publication.release_id
            and verification.expected_manifest_hash == publication.manifest_hash
            and verification.actual_manifest_hash == publication.manifest_hash
            and verification.stored_manifest_hash == publication.manifest_hash
            and attempt.promotion.planned_manifest_hash == publication.manifest_hash
        )
        state = PromotionState.PUBLISHED if passed else PromotionState.FAILED
        verify_status = VerifyStatus.PASSED if passed else VerifyStatus.FAILED
        error_code = None if passed else "CONTENT_VERIFY_FAILED"
        async with self.engine.begin() as connection:
            current = await self._locked_promotion(connection, attempt.promotion.id)
            if current["state"] != PromotionState.PENDING.value:
                return PromotionRecord.from_record(current)
            result = await connection.execute(
                sa.update(environment_promotions)
                .where(
                    environment_promotions.c.id == attempt.promotion.id,
                    environment_promotions.c.state == PromotionState.PENDING.value,
                )
                .values(
                    state=state.value,
                    target_release_id=publication.release_id,
                    verify_status=verify_status.value,
                    error_code=error_code,
                    completed_at=now,
                )
                .returning(*environment_promotions.c)
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise AdminDependencyUnavailable()
            record = PromotionRecord.from_record(row)
            await self._complete_idempotency(
                connection,
                attempt.idempotency_id,
                _promotion_response(record),
                status_code=200,
                resource_id=record.id,
                now=now,
            )
            await self._audit(
                connection,
                f"audit_{uuid.uuid4().hex}",
                attempt.executor_actor_id or record.actor_id,
                "PROMOTION_PUBLISHED" if passed else "PROMOTION_VERIFY_FAILED",
                record.id,
                None,
                None,
                {
                    "releaseId": publication.release_id,
                    "manifestHash": publication.manifest_hash,
                    "verifyStatus": verify_status.value,
                    "initiatorActorId": record.actor_id,
                },
                now,
            )
            return record

    async def fail_promotion(
        self,
        attempt: PromotionAttempt,
        error: AdminApiError,
        *,
        now: datetime,
    ) -> PromotionRecord:
        state = (
            PromotionState.CONFLICT
            if error.code in {"CONTENT_RELEASE_HEAD_CONFLICT", "CONTENT_IMMUTABLE_VERSION_CONFLICT"}
            else PromotionState.FAILED
        )
        async with self.engine.begin() as connection:
            result = await connection.execute(
                sa.update(environment_promotions)
                .where(
                    environment_promotions.c.id == attempt.promotion.id,
                    environment_promotions.c.state == PromotionState.PENDING.value,
                )
                .values(state=state.value, error_code=error.code, completed_at=now)
            )
            if result.rowcount != 1:
                current = await self._locked_promotion(connection, attempt.promotion.id)
                if current["state"] == PromotionState.PENDING.value:
                    raise AdminDependencyUnavailable()
                return PromotionRecord.from_record(current)
            await self._complete_idempotency(
                connection,
                attempt.idempotency_id,
                _error_response(error),
                status_code=error.status_code,
                resource_id=attempt.promotion.id,
                now=now,
            )
            await self._audit(
                connection,
                f"audit_{uuid.uuid4().hex}",
                attempt.executor_actor_id or attempt.promotion.actor_id,
                "PROMOTION_FAILED",
                attempt.promotion.id,
                None,
                None,
                {
                    "errorCode": error.code,
                    "state": state.value,
                    "initiatorActorId": attempt.promotion.actor_id,
                },
                now,
            )
            current = await self._locked_promotion(connection, attempt.promotion.id)
            return PromotionRecord.from_record(current)

    async def get_promotion(self, promotion_id: str) -> PromotionRecord | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        sa.select(environment_promotions).where(
                            environment_promotions.c.id == promotion_id
                        )
                    )
                )
                .mappings()
                .first()
            )
            return None if row is None else PromotionRecord.from_record(row)

    async def prepare_reconciliation(
        self,
        promotion_id: str,
        actor: AdminPrincipal,
    ) -> PromotionAttempt | PromotionRecord:
        """Load recovery identity from the PENDING row, never from the mutable draft."""

        async with self.engine.begin() as connection:
            current = await self._locked_promotion(connection, promotion_id, not_found=True)
            await self._authorize_actor(connection, actor.actor_id, current["environment"])
            record = PromotionRecord.from_record(current)
            if record.state is not PromotionState.PENDING:
                return record
            if record.authoring_revision_id is None or record.planned_manifest_hash is None:
                raise AdminDependencyUnavailable()

            revision_row = await self._locked_revision(connection, record.authoring_revision_id)
            revision = await self._authoring._revision_from_row(connection, revision_row)
            self._validate_revision(revision_row, revision, record.closure_digest)

            correlation_rows = (
                await connection.execute(
                    sa.select(audit_events.c.idempotency_key)
                    .where(
                        audit_events.c.action == "PROMOTION_PENDING",
                        audit_events.c.target_type == "PROMOTION",
                        audit_events.c.target_id == promotion_id,
                    )
                    .order_by(audit_events.c.created_at, audit_events.c.id)
                    .limit(2)
                    .with_for_update()
                )
            ).all()
            if len(correlation_rows) != 1 or correlation_rows[0].idempotency_key is None:
                raise AdminDependencyUnavailable()
            idempotency = (
                (
                    await connection.execute(
                        sa.select(idempotency_records)
                        .where(
                            idempotency_records.c.actor_id == record.actor_id,
                            idempotency_records.c.operation == _OPERATION,
                            idempotency_records.c.idempotency_key
                            == correlation_rows[0].idempotency_key,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .first()
            )
            if idempotency is None or idempotency["state"] != "IN_PROGRESS":
                raise AdminDependencyUnavailable()
            return PromotionAttempt(
                record,
                revision,
                idempotency["id"],
                executor_actor_id=actor.actor_id,
            )

    @staticmethod
    async def _authenticate_actor(connection: AsyncConnection, actor_id: str) -> None:
        status = (
            await connection.execute(
                sa.select(principals.c.status)
                .where(principals.c.actor_id == actor_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if status != "ACTIVE":
            raise admin_forbidden()

    @staticmethod
    async def _authorize_actor(
        connection: AsyncConnection, actor_id: str, environment: str
    ) -> None:
        role = "PRODUCTION_PUBLISHER" if environment == "production" else "PROMOTER"
        status = (
            await connection.execute(
                sa.select(principals.c.status)
                .where(principals.c.actor_id == actor_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        binding = (
            await connection.execute(
                sa.select(role_bindings.c.id)
                .where(
                    role_bindings.c.actor_id == actor_id,
                    role_bindings.c.role == role,
                    role_bindings.c.revoked_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if status != "ACTIVE" or binding is None:
            raise admin_forbidden()

    @staticmethod
    async def _authorize_approver(connection: AsyncConnection, actor_id: str) -> None:
        status = (
            await connection.execute(
                sa.select(principals.c.status)
                .where(principals.c.actor_id == actor_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        binding = (
            await connection.execute(
                sa.select(role_bindings.c.id)
                .where(
                    role_bindings.c.actor_id == actor_id,
                    role_bindings.c.role == "REVIEWER",
                    role_bindings.c.revoked_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if status != "ACTIVE" or binding is None:
            raise _admin_error("APPROVED_FINGERPRINT_CONFLICT")

    @staticmethod
    async def _locked_draft(connection: AsyncConnection, draft_id: str) -> Mapping[str, Any]:
        row = (
            (
                await connection.execute(
                    sa.select(content_drafts)
                    .where(content_drafts.c.id == draft_id)
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DraftNotFound()
        return row

    @staticmethod
    async def _locked_revision(connection: AsyncConnection, revision_id: str) -> Mapping[str, Any]:
        row = (
            (
                await connection.execute(
                    sa.select(authoring_revisions)
                    .where(authoring_revisions.c.id == revision_id)
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise CharacterPackInvalid("revision")
        return row

    @staticmethod
    async def _locked_review(
        connection: AsyncConnection, draft_id: str, draft_version: int
    ) -> Mapping[str, Any] | None:
        return (
            (
                await connection.execute(
                    sa.select(draft_reviews)
                    .where(
                        draft_reviews.c.draft_id == draft_id,
                        draft_reviews.c.draft_version == draft_version,
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )

    @staticmethod
    async def _locked_evidence(
        connection: AsyncConnection, draft_id: str, revision_id: str
    ) -> tuple[Mapping[str, Any], ...]:
        result = await connection.execute(
            sa.select(draft_evidence)
            .where(
                draft_evidence.c.draft_id == draft_id,
                draft_evidence.c.authoring_revision_id == revision_id,
                draft_evidence.c.deleted_at.is_(None),
            )
            .order_by(draft_evidence.c.id)
            .with_for_update()
        )
        return tuple(result.mappings())

    @staticmethod
    def _validate_revision(revision_row, revision, closure_digest: str) -> None:
        if (
            revision_row["validation_state"] != "VALIDATED"
            or revision.change_type is not revision.scope.kind
        ):
            raise CharacterPackInvalid("revision")
        if snapshot_digest(revision.documents) != revision_row["snapshot_digest"]:
            raise CharacterPackInvalid("revision")
        for document in revision.documents:
            if _canonical_hash(document.body) != document.body_sha256:
                raise CharacterPackInvalid(document.key.document_type)
        try:
            raw = revision.validation_report
            if not isinstance(raw, Mapping):
                raise ValueError
            report = ValidationReport.from_dict(raw)
        except (KeyError, TypeError, ValueError):
            raise CharacterPackInvalid("revision") from None
        if report.findings or report.closure_digest != closure_digest:
            raise _admin_error("APPROVED_FINGERPRINT_CONFLICT")

    @staticmethod
    async def _validate_source_lineage(
        connection: AsyncConnection, command: PromotionCommand
    ) -> None:
        found = (
            await connection.execute(
                sa.select(environment_promotions.c.id).where(
                    environment_promotions.c.environment == command.source_environment,
                    environment_promotions.c.target_release_id == command.source_release_id,
                    environment_promotions.c.state == PromotionState.PUBLISHED.value,
                    environment_promotions.c.draft_id == command.draft_id,
                    environment_promotions.c.draft_version == command.draft_version,
                )
            )
        ).first()
        if found is None:
            raise _admin_error("PROMOTION_INTENT_CONFLICT")

    @staticmethod
    async def _claim_idempotency(
        connection: AsyncConnection,
        *,
        actor_id: str,
        key: str,
        request_hash: str,
        claim_id: str,
        now: datetime,
    ) -> Mapping[str, Any] | None:
        inserted = (
            await connection.execute(
                pg_insert(idempotency_records)
                .values(
                    id=claim_id,
                    actor_id=actor_id,
                    operation=_OPERATION,
                    idempotency_key=key,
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
        if inserted is not None:
            return None
        row = (
            (
                await connection.execute(
                    sa.select(idempotency_records)
                    .where(
                        idempotency_records.c.actor_id == actor_id,
                        idempotency_records.c.operation == _OPERATION,
                        idempotency_records.c.idempotency_key == key,
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AdminDependencyUnavailable()
        if row["request_hash"] != request_hash:
            raise _admin_error("IDEMPOTENCY_KEY_REUSED")
        response = row.get("response_body")
        if row["state"] != "COMPLETED" or not isinstance(response, Mapping):
            raise _admin_error("IDEMPOTENCY_IN_PROGRESS")
        return response

    @staticmethod
    def _resolved_idempotency_response(
        row: Mapping[str, Any], request_hash: str
    ) -> Mapping[str, Any]:
        if row["request_hash"] != request_hash:
            raise _admin_error("IDEMPOTENCY_KEY_REUSED")
        response = row.get("response_body")
        if row["state"] != "COMPLETED" or not isinstance(response, Mapping):
            raise _admin_error("IDEMPOTENCY_IN_PROGRESS")
        return response

    @staticmethod
    async def _complete_idempotency(
        connection: AsyncConnection,
        claim_id: str,
        response: Mapping[str, Any],
        *,
        status_code: int,
        resource_id: str,
        now: datetime,
    ) -> None:
        result = await connection.execute(
            sa.update(idempotency_records)
            .where(
                idempotency_records.c.id == claim_id,
                idempotency_records.c.state == "IN_PROGRESS",
            )
            .values(
                state="COMPLETED",
                status_code=status_code,
                response_body=dict(response),
                resource_type="PROMOTION",
                resource_id=resource_id,
                completed_at=now,
            )
        )
        if result.rowcount != 1:
            raise AdminDependencyUnavailable()

    @staticmethod
    async def _locked_promotion(
        connection: AsyncConnection,
        promotion_id: str,
        *,
        not_found: bool = False,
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
            if not_found:
                raise PromotionNotFound()
            raise AdminDependencyUnavailable()
        return row

    @staticmethod
    async def _audit(
        connection: AsyncConnection,
        audit_id: str,
        actor_id: str,
        action: str,
        target_id: str,
        request_id: str | None,
        idempotency_key: str | None,
        metadata: Mapping[str, Any],
        now: datetime,
    ) -> None:
        await connection.execute(
            sa.insert(audit_events).values(
                id=audit_id,
                actor_id=actor_id,
                action=action,
                target_type="PROMOTION",
                target_id=target_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=dict(metadata),
                created_at=now,
            )
        )


def _promotion_response(record: PromotionRecord) -> dict[str, Any]:
    values = {
        "id": record.id,
        "draft_id": record.draft_id,
        "draft_version": record.draft_version,
        "environment": record.environment,
        "state": record.state.value,
        "actor_id": record.actor_id,
        "review_id": record.review_id,
        "authoring_revision_id": record.authoring_revision_id,
        "planned_manifest_hash": record.planned_manifest_hash,
        "artifact_sha256": record.artifact_sha256,
        "closure_digest": record.closure_digest,
        "expected_release_id": record.expected_release_id,
        "source_environment": record.source_environment,
        "source_release_id": record.source_release_id,
        "target_release_id": record.target_release_id,
        "verify_status": None if record.verify_status is None else record.verify_status.value,
        "error_code": record.error_code,
        "created_at": record.created_at.isoformat(),
        "completed_at": None if record.completed_at is None else record.completed_at.isoformat(),
    }
    return {"promotion": values}


def _promotion_or_error(response: Mapping[str, Any]) -> PromotionRecord:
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
    raw = response.get("promotion")
    if not isinstance(raw, Mapping):
        raise AdminDependencyUnavailable()
    values = dict(raw)
    try:
        values["created_at"] = datetime.fromisoformat(values["created_at"])
        completed = values.get("completed_at")
        values["completed_at"] = None if completed is None else datetime.fromisoformat(completed)
        return PromotionRecord.from_record(values)
    except (KeyError, TypeError, ValueError):
        raise AdminDependencyUnavailable() from None


def _error_response(error: AdminApiError) -> dict[str, Any]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": dict(error.details),
            "statusCode": error.status_code,
        }
    }


def _canonical_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _admin_error(code: str) -> AdminApiError:
    contracts = {
        "APPROVED_FINGERPRINT_CONFLICT": ("승인 지문이 일치하지 않습니다.", False, 409),
        "IDEMPOTENCY_IN_PROGRESS": ("동일한 요청이 처리 중입니다.", True, 409),
        "IDEMPOTENCY_KEY_REUSED": ("멱등성 키가 다른 요청에 사용되었습니다.", False, 409),
        "PROMOTION_INTENT_CONFLICT": ("배포 요청이 충돌합니다.", False, 409),
    }
    message, retryable, status_code = contracts[code]
    return AdminApiError(code, message, retryable, {}, status_code)


__all__ = ["SqlPromotionRepository"]

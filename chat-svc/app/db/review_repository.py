"""Transactional persistence for draft evidence and terminal reviews."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from functools import wraps
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.errors import AdminApiError
from app.db.schema import (
    audit_events,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
    draft_evidence,
    draft_reviews,
    idempotency_records,
)
from app.domain.admin import (
    DraftEvidence,
    DraftNotFound,
    DraftRecord,
    DraftReviewConflict,
    DraftState,
    DraftStateConflict,
    EvidenceIncomplete,
    ReviewDecision,
    ReviewMutationResult,
    ReviewRecord,
    admin_forbidden,
    admin_input_invalid,
)
from app.domain.authoring import AdminDependencyUnavailable, DocumentKey
from app.services.revisions import CharacterPackInvalid, RevisionDocument, snapshot_digest
from app.services.validation import (
    EvidenceArtifactError,
    ValidationReport,
    missing_evidence,
    required_evidence,
    validate_evidence_artifact,
)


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


class SqlDraftReviewRepositoryMixin:
    """Atomic review lifecycle mixed into the authoring repository."""

    engine: AsyncEngine

    @_translate_persistence_errors
    async def create_draft_from_revision(
        self,
        *,
        authoring_revision_id: str,
        release_notes: str | None,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> ReviewMutationResult:
        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation="CREATE_DRAFT",
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            if replay is not None:
                return _mutation_or_error(replay)

            revision_row = (
                (
                    await connection.execute(
                        sa.select(authoring_revisions)
                        .where(authoring_revisions.c.id == authoring_revision_id)
                        .with_for_update()
                    )
                )
                .mappings()
                .first()
            )
            if revision_row is None:
                raise AdminApiError(
                    "AUTHORING_REVISION_NOT_FOUND",
                    "작성 리비전을 찾을 수 없습니다.",
                    False,
                    {},
                    404,
                )
            if revision_row["created_by"] != actor_id:
                raise admin_forbidden()

            existing = await connection.scalar(
                sa.select(content_drafts.c.id).where(
                    content_drafts.c.authoring_revision_id == authoring_revision_id
                )
            )
            if existing is not None:
                raise DraftStateConflict()

            rows = (
                (
                    await connection.execute(
                        sa.select(authoring_revision_documents)
                        .where(authoring_revision_documents.c.revision_id == authoring_revision_id)
                        .order_by(
                            authoring_revision_documents.c.document_type,
                            authoring_revision_documents.c.document_key,
                        )
                    )
                )
                .mappings()
                .all()
            )
            documents = tuple(
                RevisionDocument(
                    DocumentKey(row["document_type"], row["document_key"]),
                    row["body"],
                    row["body_sha256"],
                )
                for row in rows
            )
            if (
                not documents
                or any(
                    _canonical_json_digest(document.body) != document.body_sha256
                    for document in documents
                )
                or snapshot_digest(documents) != revision_row["snapshot_digest"]
            ):
                raise CharacterPackInvalid("revision")
            quest = next(
                (
                    document.body
                    for document in documents
                    if document.key == DocumentKey("QUEST", "main")
                ),
                None,
            )
            quest_revision = None if quest is None else quest.get("questRevision")
            if not isinstance(quest_revision, str) or not 1 <= len(quest_revision) <= 128:
                raise CharacterPackInvalid("QUEST")

            draft = DraftRecord(
                id=id_factory("draft"),
                state=DraftState.DRAFT,
                draft_version=1,
                artifact_uri=f"authoring-revision://{authoring_revision_id}",
                artifact_sha256=revision_row["snapshot_digest"],
                quest_revision=quest_revision,
                authoring_revision_id=authoring_revision_id,
                evidence_digest=None,
                closure_digest=None,
                closure_report=None,
                release_notes=release_notes,
                created_by=revision_row["created_by"],
                submitted_by=None,
                created_at=now,
                updated_at=now,
                validated_at=None,
                submitted_at=None,
            )
            await connection.execute(pg_insert(content_drafts).values(draft.to_record()))
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_CREATED",
                target_id=draft.id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(draft),
                now=now,
            )
            response = _mutation_response(draft, audit_id=audit_id)
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="CREATE_DRAFT",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=201,
                resource_type="DRAFT",
                resource_id=draft.id,
                now=now,
            )
            return ReviewMutationResult(draft=draft, audit_id=audit_id)

    @_translate_persistence_errors
    async def get_draft(self, draft_id: str) -> DraftRecord | None:
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(content_drafts).where(content_drafts.c.id == draft_id)
            )
            row = result.mappings().first()
            return None if row is None else DraftRecord.from_record(row)

    @_translate_persistence_errors
    async def list_evidence(
        self,
        draft_id: str,
        *,
        include_deleted: bool = False,
    ) -> tuple[DraftEvidence, ...]:
        query = sa.select(draft_evidence).where(draft_evidence.c.draft_id == draft_id)
        if not include_deleted:
            query = query.where(draft_evidence.c.deleted_at.is_(None))
        query = query.order_by(draft_evidence.c.created_at, draft_evidence.c.id)
        async with self.engine.connect() as connection:
            result = await connection.execute(query)
            return tuple(DraftEvidence.from_record(row) for row in result.mappings())

    @_translate_persistence_errors
    async def replay_review_mutation(
        self,
        *,
        operation: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> ReviewMutationResult | None:
        table = idempotency_records
        async with self.engine.connect() as connection:
            result = await connection.execute(
                sa.select(table).where(
                    table.c.actor_id == actor_id,
                    table.c.operation == operation,
                    table.c.idempotency_key == idempotency_key,
                )
            )
            row = result.mappings().first()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise _admin_error("IDEMPOTENCY_KEY_REUSED")
        response = row.get("response_body")
        if row["state"] != "COMPLETED" or not isinstance(response, Mapping):
            raise _admin_error("IDEMPOTENCY_IN_PROGRESS")
        return _mutation_or_error(response)

    @_translate_persistence_errors
    async def begin_draft_validation(
        self,
        *,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[str, ReviewMutationResult | None]:
        """Persist the idempotency winner before invoking the external ledger check."""

        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation="VALIDATE_DRAFT",
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            return claim_id, None if replay is None else _mutation_or_error(replay)

    @_translate_persistence_errors
    async def release_draft_validation_claim(
        self,
        *,
        claim_id: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> None:
        """Release only this request's still-live pre-side-effect validation claim."""

        async with self.engine.begin() as connection:
            await connection.execute(
                sa.delete(idempotency_records).where(
                    idempotency_records.c.id == claim_id,
                    idempotency_records.c.actor_id == actor_id,
                    idempotency_records.c.operation == "VALIDATE_DRAFT",
                    idempotency_records.c.idempotency_key == idempotency_key,
                    idempotency_records.c.request_hash == request_hash,
                    idempotency_records.c.state == "IN_PROGRESS",
                )
            )

    @_translate_persistence_errors
    async def mark_draft_validated(
        self,
        draft_id: str,
        expected_draft_version: int,
        *,
        claim_id: str,
        authoring_revision_id: str,
        report: ValidationReport,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[DraftRecord, str]:
        async with self.engine.begin() as connection:
            current = await self._locked_draft(connection, draft_id)
            current.check_version(expected_draft_version)
            if (
                current.state not in {DraftState.DRAFT, DraftState.VALIDATED}
                or current.authoring_revision_id != authoring_revision_id
            ):
                raise DraftStateConflict()
            revision_result = await connection.execute(
                sa.select(authoring_revisions)
                .where(authoring_revisions.c.id == authoring_revision_id)
                .with_for_update()
            )
            revision_row = revision_result.mappings().first()
            if revision_row is None:
                raise CharacterPackInvalid("revision")
            revision_update = await connection.execute(
                sa.update(authoring_revisions)
                .where(
                    authoring_revisions.c.id == authoring_revision_id,
                    authoring_revisions.c.snapshot_digest == revision_row["snapshot_digest"],
                )
                .values(
                    validation_state="VALIDATED",
                    validation_report=report.to_dict(),
                )
            )
            if revision_update.rowcount != 1:
                raise DraftStateConflict()
            validated = replace(
                current,
                state=DraftState.VALIDATED,
                evidence_digest=None,
                closure_digest=report.closure_digest,
                closure_report=report.to_dict(),
                submitted_by=None,
                validated_at=now,
                submitted_at=None,
                updated_at=now,
            )
            await self._update_draft(connection, validated, current)
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_VALIDATED",
                target_id=draft_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(validated),
                now=now,
            )
            response = _mutation_response(validated, audit_id=audit_id)
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="VALIDATE_DRAFT",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=200,
                resource_type="DRAFT",
                resource_id=draft_id,
                now=now,
            )
            return validated, audit_id

    @_translate_persistence_errors
    async def fail_draft_validation(
        self,
        draft_id: str,
        expected_draft_version: int,
        *,
        claim_id: str,
        authoring_revision_id: str,
        invalid_report: Mapping[str, Any],
        error: AdminApiError,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> None:
        """Atomically persist a terminal validation failure and its replay record."""

        async with self.engine.begin() as connection:
            current = await self._locked_draft(connection, draft_id)
            current.check_version(expected_draft_version)
            if current.authoring_revision_id != authoring_revision_id:
                raise DraftStateConflict()
            revision_result = await connection.execute(
                sa.select(authoring_revisions)
                .where(authoring_revisions.c.id == authoring_revision_id)
                .with_for_update()
            )
            revision_row = revision_result.mappings().first()
            if revision_row is None:
                raise CharacterPackInvalid("revision")
            update = await connection.execute(
                sa.update(authoring_revisions)
                .where(
                    authoring_revisions.c.id == authoring_revision_id,
                    authoring_revisions.c.snapshot_digest == revision_row["snapshot_digest"],
                )
                .values(validation_state="INVALID", validation_report=dict(invalid_report))
            )
            if update.rowcount != 1:
                raise DraftStateConflict()
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_VALIDATION_FAILED",
                target_id=draft_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(current) | {"validationError": error.code},
                now=now,
            )
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="VALIDATE_DRAFT",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=_error_response(error),
                status_code=error.status_code,
                resource_type="DRAFT",
                resource_id=draft_id,
                now=now,
            )

    @_translate_persistence_errors
    async def submit_draft(
        self,
        draft_id: str,
        draft_version: int,
        *,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[DraftRecord, str]:
        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation="SUBMIT_DRAFT",
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            if replay is not None:
                return _draft_from_response(replay), _audit_id_from_response(replay)
            current = await self._locked_draft(connection, draft_id)
            current.check_version(draft_version)
            if current.state is not DraftState.VALIDATED or current.closure_digest is None:
                raise DraftStateConflict()
            submitted = replace(
                current,
                state=DraftState.SUBMITTED,
                submitted_by=actor_id,
                submitted_at=now,
                updated_at=now,
            )
            await self._update_draft(connection, submitted, current)
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_SUBMITTED",
                target_id=draft_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(submitted),
                now=now,
            )
            response = _mutation_response(submitted, audit_id=audit_id)
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="SUBMIT_DRAFT",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=200,
                resource_type="DRAFT",
                resource_id=draft_id,
                now=now,
            )
            return submitted, audit_id

    @_translate_persistence_errors
    async def add_draft_evidence(
        self,
        evidence: DraftEvidence,
        *,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[DraftEvidence, DraftRecord, str]:
        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation="ADD_DRAFT_EVIDENCE",
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            if replay is not None:
                return (
                    _evidence_from_response(replay),
                    _draft_from_response(replay),
                    _audit_id_from_response(replay),
                )
            current = await self._locked_draft(connection, evidence.draft_id)
            if current.authoring_revision_id != evidence.authoring_revision_id:
                raise DraftStateConflict()
            revision_result = await connection.execute(
                sa.select(authoring_revisions)
                .where(authoring_revisions.c.id == evidence.authoring_revision_id)
                .with_for_update()
            )
            revision_row = revision_result.mappings().first()
            if revision_row is None or revision_row["validation_state"] != "VALIDATED":
                raise CharacterPackInvalid("revision")
            try:
                raw_report = revision_row["validation_report"]
                if not isinstance(raw_report, Mapping):
                    raise ValueError
                report = ValidationReport.from_dict(raw_report)
                if report.closure_digest != current.closure_digest:
                    raise DraftStateConflict()
                validate_evidence_artifact(evidence, report)
            except EvidenceArtifactError:
                raise admin_input_invalid() from None
            except (KeyError, TypeError, ValueError):
                raise CharacterPackInvalid("revision") from None
            updated = current.after_evidence_change(now)
            await connection.execute(pg_insert(draft_evidence).values(evidence.to_record()))
            await self._update_draft(connection, updated, current)
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_EVIDENCE_ADDED",
                target_id=evidence.id,
                target_type="DRAFT_EVIDENCE",
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(updated)
                | {
                    "draftId": updated.id,
                    "evidenceId": evidence.id,
                    "scenario": evidence.scenario,
                    "contentSha256": evidence.content_sha256,
                },
                now=now,
            )
            response = _mutation_response(updated, evidence=evidence, audit_id=audit_id)
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="ADD_DRAFT_EVIDENCE",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=201,
                resource_type="DRAFT_EVIDENCE",
                resource_id=evidence.id,
                now=now,
            )
            return evidence, updated, audit_id

    @_translate_persistence_errors
    async def soft_delete_draft_evidence(
        self,
        draft_id: str,
        evidence_id: str,
        *,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[DraftEvidence, DraftRecord, str]:
        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation="DELETE_DRAFT_EVIDENCE",
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            if replay is not None:
                return (
                    _evidence_from_response(replay),
                    _draft_from_response(replay),
                    _audit_id_from_response(replay),
                )
            current = await self._locked_draft(connection, draft_id)
            evidence_result = await connection.execute(
                sa.select(draft_evidence)
                .where(
                    draft_evidence.c.id == evidence_id,
                    draft_evidence.c.draft_id == draft_id,
                    draft_evidence.c.deleted_at.is_(None),
                )
                .with_for_update()
            )
            evidence_row = evidence_result.mappings().first()
            if evidence_row is None:
                raise DraftNotFound()
            existing = DraftEvidence.from_record(evidence_row)
            updated = current.after_evidence_change(now)
            await self._update_draft(connection, updated, current)
            delete_result = await connection.execute(
                sa.update(draft_evidence)
                .where(
                    draft_evidence.c.id == evidence_id,
                    draft_evidence.c.draft_id == draft_id,
                    draft_evidence.c.deleted_at.is_(None),
                )
                .values(deleted_by=actor_id, deleted_at=now)
            )
            if delete_result.rowcount != 1:
                raise DraftStateConflict()
            deleted = replace(existing, deleted_by=actor_id, deleted_at=now)
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action="DRAFT_EVIDENCE_DELETED",
                target_id=evidence_id,
                target_type="DRAFT_EVIDENCE",
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(updated)
                | {"draftId": draft_id, "evidenceId": evidence_id},
                now=now,
            )
            response = _mutation_response(updated, evidence=deleted, audit_id=audit_id)
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation="DELETE_DRAFT_EVIDENCE",
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=200,
                resource_type="DRAFT_EVIDENCE",
                resource_id=evidence_id,
                now=now,
            )
            return deleted, updated, audit_id

    @_translate_persistence_errors
    async def review_draft(
        self,
        *,
        draft_id: str,
        draft_version: int,
        decision: str,
        reason: str,
        actor_id: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[ReviewRecord, DraftRecord, str]:
        operation = "REVIEW_DRAFT"
        async with self.engine.begin() as connection:
            claim_id, replay = await self._claim_idempotency(
                connection,
                operation=operation,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=id_factory,
            )
            if replay is not None:
                return (
                    _review_from_response(replay),
                    _draft_from_response(replay),
                    _audit_id_from_response(replay),
                )
            current = await self._locked_draft(connection, draft_id)
            current.check_version(draft_version)
            if current.state is not DraftState.SUBMITTED or current.closure_digest is None:
                raise DraftStateConflict()
            if actor_id in {current.created_by, current.submitted_by}:
                raise _admin_error("ADMIN_FORBIDDEN")
            existing_result = await connection.execute(
                sa.select(draft_reviews.c.id).where(
                    draft_reviews.c.draft_id == draft_id,
                    draft_reviews.c.draft_version == draft_version,
                )
            )
            if existing_result.first() is not None:
                raise DraftReviewConflict()
            resolved_decision = ReviewDecision(decision)
            digest: str | None = None
            if resolved_decision is ReviewDecision.APPROVED:
                if current.authoring_revision_id is None:
                    raise CharacterPackInvalid("revision")
                revision_result = await connection.execute(
                    sa.select(authoring_revisions)
                    .where(authoring_revisions.c.id == current.authoring_revision_id)
                    .with_for_update()
                )
                revision_row = revision_result.mappings().first()
                if revision_row is None or revision_row["validation_state"] != "VALIDATED":
                    raise CharacterPackInvalid("revision")
                revision = await self._revision_from_row(connection, revision_row)
                try:
                    raw_report = revision.validation_report
                    if not isinstance(raw_report, Mapping):
                        raise ValueError
                    report = ValidationReport.from_dict(raw_report)
                except (KeyError, TypeError, ValueError):
                    raise CharacterPackInvalid("revision") from None
                if report.closure_digest != current.closure_digest:
                    raise DraftStateConflict()
                authoritative_requirements = required_evidence(revision.scope, report)
                evidence_result = await connection.execute(
                    sa.select(draft_evidence)
                    .where(
                        draft_evidence.c.draft_id == draft_id,
                        draft_evidence.c.authoring_revision_id == current.authoring_revision_id,
                        draft_evidence.c.deleted_at.is_(None),
                    )
                    .order_by(draft_evidence.c.id)
                    .with_for_update()
                )
                active = tuple(DraftEvidence.from_record(row) for row in evidence_result.mappings())
                if missing_evidence(authoritative_requirements, active, report):
                    raise EvidenceIncomplete()
                digest = _active_evidence_digest(active)
            review = ReviewRecord(
                id=id_factory("review"),
                draft_id=draft_id,
                draft_version=draft_version,
                decision=resolved_decision,
                actor_id=actor_id,
                artifact_sha256=current.artifact_sha256,
                closure_digest=current.closure_digest,
                evidence_digest=digest,
                reason=reason,
                created_at=now,
            )
            reviewed = current.with_review(review, now)
            await connection.execute(pg_insert(draft_reviews).values(review.to_record()))
            await self._update_draft(connection, reviewed, current)
            audit_id = id_factory("audit")
            await self._append_audit(
                connection,
                audit_id=audit_id,
                actor_id=actor_id,
                action=(
                    "DRAFT_APPROVED"
                    if resolved_decision is ReviewDecision.APPROVED
                    else "DRAFT_REJECTED"
                ),
                target_id=draft_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=_draft_metadata(reviewed)
                | {
                    "reviewId": review.id,
                    "decision": resolved_decision.value,
                    "evidenceDigest": digest,
                },
                now=now,
            )
            response = _mutation_response(
                reviewed,
                review=review,
                audit_id=audit_id,
            )
            await self._complete_idempotency(
                connection,
                claim_id=claim_id,
                actor_id=actor_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response=response,
                status_code=200,
                resource_type="REVIEW",
                resource_id=review.id,
                now=now,
            )
            return review, reviewed, audit_id

    async def _locked_draft(
        self,
        connection: AsyncConnection,
        draft_id: str,
    ) -> DraftRecord:
        result = await connection.execute(
            sa.select(content_drafts).where(content_drafts.c.id == draft_id).with_for_update()
        )
        row = result.mappings().first()
        if row is None:
            raise DraftNotFound()
        return DraftRecord.from_record(row)

    async def _update_draft(
        self,
        connection: AsyncConnection,
        updated: DraftRecord,
        previous: DraftRecord,
    ) -> None:
        values = updated.to_record()
        values.pop("id")
        result = await connection.execute(
            sa.update(content_drafts)
            .where(
                content_drafts.c.id == previous.id,
                content_drafts.c.draft_version == previous.draft_version,
                content_drafts.c.state == previous.state.value,
            )
            .values(**values)
        )
        if result.rowcount != 1:
            raise DraftStateConflict()

    async def _claim_idempotency(
        self,
        connection: AsyncConnection,
        *,
        operation: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        id_factory: Callable[[str], str],
    ) -> tuple[str, Mapping[str, Any] | None]:
        record_id = id_factory("idem")
        table = idempotency_records
        result = await connection.execute(
            pg_insert(table)
            .values(
                id=record_id,
                actor_id=actor_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                state="IN_PROGRESS",
                created_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    table.c.actor_id,
                    table.c.operation,
                    table.c.idempotency_key,
                ]
            )
            .returning(table.c.id)
        )
        if result.scalar_one_or_none() is not None:
            return record_id, None
        winner_result = await connection.execute(
            sa.select(table)
            .where(
                table.c.actor_id == actor_id,
                table.c.operation == operation,
                table.c.idempotency_key == idempotency_key,
            )
            .with_for_update()
        )
        winner = winner_result.mappings().first()
        if winner is None:
            raise AdminDependencyUnavailable()
        if winner["request_hash"] != request_hash:
            raise _admin_error("IDEMPOTENCY_KEY_REUSED")
        response = winner.get("response_body")
        if winner["state"] != "COMPLETED" or not isinstance(response, Mapping):
            raise _admin_error("IDEMPOTENCY_IN_PROGRESS")
        return winner["id"], response

    async def _complete_idempotency(
        self,
        connection: AsyncConnection,
        *,
        claim_id: str,
        actor_id: str,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        response: Mapping[str, Any],
        status_code: int,
        resource_type: str,
        resource_id: str,
        now: datetime,
    ) -> None:
        result = await connection.execute(
            sa.update(idempotency_records)
            .where(
                idempotency_records.c.id == claim_id,
                idempotency_records.c.actor_id == actor_id,
                idempotency_records.c.operation == operation,
                idempotency_records.c.idempotency_key == idempotency_key,
                idempotency_records.c.request_hash == request_hash,
                idempotency_records.c.state == "IN_PROGRESS",
            )
            .values(
                state="COMPLETED",
                status_code=status_code,
                response_body=dict(response),
                resource_type=resource_type,
                resource_id=resource_id,
                completed_at=now,
            )
        )
        if result.rowcount != 1:
            raise AdminDependencyUnavailable()

    async def _append_audit(
        self,
        connection: AsyncConnection,
        *,
        audit_id: str,
        actor_id: str,
        action: str,
        target_id: str,
        request_id: str,
        idempotency_key: str,
        metadata: Mapping[str, Any],
        now: datetime,
        target_type: str = "DRAFT",
    ) -> None:
        await connection.execute(
            pg_insert(audit_events).values(
                id=audit_id,
                actor_id=actor_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=dict(metadata),
                created_at=now,
            )
        )


def _mutation_response(
    draft: DraftRecord,
    *,
    audit_id: str,
    evidence: DraftEvidence | None = None,
    review: ReviewRecord | None = None,
) -> dict[str, Any]:
    return {
        "draft": _record_to_wire(draft.to_record()),
        "evidence": None if evidence is None else _record_to_wire(evidence.to_record()),
        "review": None if review is None else _record_to_wire(review.to_record()),
        "auditId": audit_id,
    }


def _mutation_from_response(response: Mapping[str, Any]) -> ReviewMutationResult:
    return ReviewMutationResult(
        draft=_draft_from_response(response),
        evidence=(None if response.get("evidence") is None else _evidence_from_response(response)),
        review=None if response.get("review") is None else _review_from_response(response),
        audit_id=_audit_id_from_response(response),
    )


def _mutation_or_error(response: Mapping[str, Any]) -> ReviewMutationResult:
    raw_error = response.get("error")
    if raw_error is None:
        return _mutation_from_response(response)
    if not isinstance(raw_error, Mapping):
        raise AdminDependencyUnavailable()
    details = raw_error.get("details")
    if not isinstance(details, Mapping):
        raise AdminDependencyUnavailable()
    try:
        raise AdminApiError(
            str(raw_error["code"]),
            str(raw_error["message"]),
            raw_error["retryable"],
            dict(details),
            int(raw_error["statusCode"]),
        )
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


def _record_to_wire(record: Mapping[str, Any]) -> dict[str, Any]:
    wire: dict[str, Any] = {}
    for key, value in record.items():
        if isinstance(value, datetime):
            wire[key] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            wire[key] = str(value)
        else:
            wire[key] = value
    return wire


def _draft_from_response(response: Mapping[str, Any]) -> DraftRecord:
    raw = response.get("draft")
    if not isinstance(raw, Mapping):
        raise AdminDependencyUnavailable()
    values = dict(raw)
    for field in ("created_at", "updated_at"):
        values[field] = _datetime_from_wire(values.get(field))
    for field in ("validated_at", "submitted_at"):
        values[field] = _datetime_from_wire(values.get(field), nullable=True)
    return DraftRecord.from_record(values)


def _evidence_from_response(response: Mapping[str, Any]) -> DraftEvidence:
    raw = response.get("evidence")
    if not isinstance(raw, Mapping):
        raise AdminDependencyUnavailable()
    values = dict(raw)
    target = values.get("target_chapter_uid")
    values["target_chapter_uid"] = None if target is None else uuid.UUID(str(target))
    values["created_at"] = _datetime_from_wire(values.get("created_at"))
    values["deleted_at"] = _datetime_from_wire(values.get("deleted_at"), nullable=True)
    return DraftEvidence.from_record(values)


def _review_from_response(response: Mapping[str, Any]) -> ReviewRecord:
    raw = response.get("review")
    if not isinstance(raw, Mapping):
        raise AdminDependencyUnavailable()
    values = dict(raw)
    values["created_at"] = _datetime_from_wire(values.get("created_at"))
    return ReviewRecord.from_record(values)


def _audit_id_from_response(response: Mapping[str, Any]) -> str:
    audit_id = response.get("auditId")
    if not isinstance(audit_id, str):
        raise AdminDependencyUnavailable()
    return audit_id


def _datetime_from_wire(value: Any, *, nullable: bool = False) -> datetime | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise AdminDependencyUnavailable()
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise AdminDependencyUnavailable() from None


def _draft_metadata(draft: DraftRecord) -> dict[str, Any]:
    return {
        "draftVersion": draft.draft_version,
        "state": draft.state.value,
        "artifactSha256": draft.artifact_sha256,
        "authoringRevisionId": draft.authoring_revision_id,
        "closureDigest": draft.closure_digest,
        "evidenceDigest": draft.evidence_digest,
    }


def _active_evidence_digest(evidence: tuple[DraftEvidence, ...]) -> str:
    material = sorted(
        [[item.id, item.content_sha256] for item in evidence if item.active],
        key=lambda item: item[0],
    )
    canonical = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _canonical_json_digest(value: object) -> str:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise CharacterPackInvalid("revision") from None
    return hashlib.sha256(encoded).hexdigest()


def _admin_error(code: str) -> AdminApiError:
    contracts = {
        "ADMIN_FORBIDDEN": ("이 작업을 수행할 권한이 없습니다.", False, 403),
        "IDEMPOTENCY_IN_PROGRESS": ("동일한 요청이 처리 중입니다.", True, 409),
        "IDEMPOTENCY_KEY_REUSED": ("멱등성 키가 다른 요청에 사용되었습니다.", False, 409),
    }
    message, retryable, status_code = contracts[code]
    return AdminApiError(code, message, retryable, {}, status_code)


__all__ = ["SqlDraftReviewRepositoryMixin"]

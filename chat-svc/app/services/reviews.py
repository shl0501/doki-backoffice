"""Evidence mutations and separation-of-duties draft review lifecycle."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Protocol

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.domain.admin import (
    DraftEvidence,
    DraftNotFound,
    DraftRecord,
    DraftState,
    DraftStateConflict,
    EvidenceIncomplete,
    EvidenceInput,
    ReviewDecision,
    ReviewMutationResult,
    admin_forbidden,
    admin_input_invalid,
)
from app.domain.authoring import AdminDependencyUnavailable, PlatformLedgerMismatch
from app.services.revisions import AuthoringRevision, CharacterPackInvalid
from app.services.validation import (
    EvidenceArtifactError,
    EvidenceRequirement,
    ValidationReport,
    ValidationService,
    missing_evidence,
    required_evidence,
    validate_evidence_artifact,
)

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")
_SCENARIO = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class ReviewRepository(Protocol):
    async def get_draft(self, draft_id: str) -> DraftRecord | None: ...

    async def get_revision(self, revision_id: str) -> AuthoringRevision | None: ...

    async def create_draft_from_revision(self, **values) -> ReviewMutationResult: ...

    async def list_evidence(
        self, draft_id: str, *, include_deleted: bool = False
    ) -> tuple[DraftEvidence, ...]: ...

    async def begin_draft_validation(self, **values) -> tuple[str, ReviewMutationResult | None]: ...

    async def release_draft_validation_claim(self, **values) -> None: ...

    async def fail_draft_validation(self, *args, **values) -> None: ...


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def canonical_content_digest(content: object) -> str:
    try:
        encoded = json.dumps(
            content,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise admin_input_invalid() from None
    return hashlib.sha256(encoded).hexdigest()


def active_evidence_digest(evidence: Iterable[DraftEvidence]) -> str:
    material = sorted(
        [[item.id, item.content_sha256] for item in evidence if item.active],
        key=lambda item: item[0],
    )
    return canonical_content_digest(material)


def request_fingerprint(
    operation: str,
    actor_id: str,
    target: str,
    payload: Mapping[str, object],
) -> str:
    return canonical_content_digest(
        {
            "operation": operation,
            "actorId": actor_id,
            "target": target,
            "payload": payload,
        }
    )


class ReviewService:
    def __init__(
        self,
        repository: ReviewRepository,
        validation_service: ValidationService | None = None,
        *,
        production: bool,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self.repository = repository
        self.validation_service = validation_service
        self.production = production
        self.clock = clock
        self.id_factory = id_factory

    async def create_draft(
        self,
        authoring_revision_id: str,
        release_notes: str | None,
        actor: AdminPrincipal,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "AUTHOR")
        revision_id = _validate_identifier(authoring_revision_id)
        _validate_correlation(request_id, idempotency_key)
        if release_notes is not None and (
            not release_notes.strip() or len(release_notes) > 2000 or "\x00" in release_notes
        ):
            raise admin_input_invalid()
        return await _dependency(
            self.repository.create_draft_from_revision(
                authoring_revision_id=revision_id,
                release_notes=release_notes,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_fingerprint(
                    "CREATE_DRAFT",
                    actor.actor_id,
                    revision_id,
                    {"releaseNotes": release_notes},
                ),
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )

    async def validate_draft(
        self,
        draft_id: str,
        expected_draft_version: int,
        actor: AdminPrincipal,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "AUTHOR")
        _validate_correlation(request_id, idempotency_key)
        payload = {"expectedDraftVersion": expected_draft_version}
        request_hash = request_fingerprint("VALIDATE_DRAFT", actor.actor_id, draft_id, payload)
        replay = await self._replay(
            operation="VALIDATE_DRAFT",
            actor_id=actor.actor_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        candidate = await self._draft(draft_id)
        candidate.check_version(expected_draft_version)
        revision_id = candidate.authoring_revision_id
        if revision_id is None:
            if self.production:
                raise CharacterPackInvalid("draft")
            raise AdminDependencyUnavailable()
        if candidate.state not in {DraftState.DRAFT, DraftState.VALIDATED}:
            raise DraftStateConflict()
        validator = self.validation_service
        if validator is None:
            raise AdminDependencyUnavailable()
        claim_id, claimed_replay = await _dependency(
            self.repository.begin_draft_validation(
                actor_id=actor.actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )
        if claimed_replay is not None:
            return claimed_replay
        try:
            report = await validator.evaluate_revision(revision_id)
        except AdminDependencyUnavailable:
            await _dependency(
                self.repository.release_draft_validation_claim(
                    claim_id=claim_id,
                    actor_id=actor.actor_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                )
            )
            raise
        except (CharacterPackInvalid, PlatformLedgerMismatch) as error:
            document = (
                "PLATFORM_LEDGER" if isinstance(error, PlatformLedgerMismatch) else "revision"
            )
            await _dependency(
                self.repository.fail_draft_validation(
                    draft_id,
                    expected_draft_version,
                    claim_id=claim_id,
                    authoring_revision_id=revision_id,
                    invalid_report={
                        "schemaVersion": "authoring-validation-report-v1",
                        "findings": [
                            {
                                "code": error.code,
                                "document": document,
                                "field": "closure",
                            }
                        ],
                    },
                    error=error,
                    actor_id=actor.actor_id,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    now=self.clock(),
                    id_factory=self.id_factory,
                )
            )
            raise
        draft, audit_id = await _dependency(
            self.repository.mark_draft_validated(
                draft_id,
                expected_draft_version,
                claim_id=claim_id,
                authoring_revision_id=revision_id,
                report=report,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )
        return ReviewMutationResult(draft=draft, audit_id=audit_id)

    async def submit(
        self,
        draft_id: str,
        draft_version: int,
        actor: AdminPrincipal,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "AUTHOR")
        _validate_correlation(request_id, idempotency_key)
        payload = {"draftVersion": draft_version}
        draft, audit_id = await _dependency(
            self.repository.submit_draft(
                draft_id,
                draft_version,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_fingerprint("SUBMIT_DRAFT", actor.actor_id, draft_id, payload),
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )
        return ReviewMutationResult(draft=draft, audit_id=audit_id)

    async def add_evidence(
        self,
        draft_id: str,
        command: EvidenceInput,
        actor: AdminPrincipal,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "AUTHOR")
        _validate_correlation(request_id, idempotency_key)
        _validate_evidence_input(command)
        actual_digest = canonical_content_digest(command.content)
        if not _SHA256.fullmatch(command.content_sha256) or actual_digest != command.content_sha256:
            raise admin_input_invalid()
        payload = {
            "scenario": command.scenario,
            "targetChapterUid": (
                str(command.target_chapter_uid) if command.target_chapter_uid is not None else None
            ),
            "model": command.model,
            "runId": command.run_id,
            "result": command.result,
            "content": command.content,
            "contentSha256": command.content_sha256,
        }
        request_hash = request_fingerprint("ADD_DRAFT_EVIDENCE", actor.actor_id, draft_id, payload)
        replay = await self._replay(
            operation="ADD_DRAFT_EVIDENCE",
            actor_id=actor.actor_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        candidate = await self._draft(draft_id)
        revision_id = _require_revision(candidate, production=self.production)
        revision = await _dependency(self.repository.get_revision(revision_id))
        if revision is None or getattr(revision, "validation_state", None) != "VALIDATED":
            raise CharacterPackInvalid("revision")
        raw_report = getattr(revision, "validation_report", None)
        if not isinstance(raw_report, Mapping):
            raise CharacterPackInvalid("revision")
        try:
            validation_report = ValidationReport.from_dict(raw_report)
        except (KeyError, TypeError, ValueError):
            raise CharacterPackInvalid("revision") from None
        if validation_report.closure_digest != candidate.closure_digest:
            raise DraftStateConflict()
        now = self.clock()
        evidence = DraftEvidence(
            id=self.id_factory("evidence"),
            draft_id=draft_id,
            authoring_revision_id=revision_id,
            scenario=command.scenario,
            target_chapter_uid=command.target_chapter_uid,
            model=command.model,
            run_id=command.run_id,
            result=command.result,
            content=command.content,
            content_sha256=actual_digest,
            created_by=actor.actor_id,
            created_at=now,
        )
        try:
            validate_evidence_artifact(evidence, validation_report)
        except EvidenceArtifactError:
            raise admin_input_invalid() from None
        stored, draft, audit_id = await _dependency(
            self.repository.add_draft_evidence(
                evidence,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=now,
                id_factory=self.id_factory,
            )
        )
        return ReviewMutationResult(draft=draft, evidence=stored, audit_id=audit_id)

    async def list_evidence(
        self,
        draft_id: str,
        actor: AdminPrincipal,
        *,
        include_deleted: bool = False,
    ) -> tuple[DraftEvidence, ...]:
        if not actor.roles.intersection({"AUTHOR", "REVIEWER"}):
            raise admin_forbidden()
        await self._draft(draft_id)
        return await _dependency(
            self.repository.list_evidence(draft_id, include_deleted=include_deleted)
        )

    async def delete_evidence(
        self,
        draft_id: str,
        evidence_id: str,
        actor: AdminPrincipal,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "AUTHOR")
        _validate_correlation(request_id, idempotency_key)
        _validate_identifier(draft_id)
        _validate_identifier(evidence_id)
        payload = {"evidenceId": evidence_id}
        evidence, draft, audit_id = await _dependency(
            self.repository.soft_delete_draft_evidence(
                draft_id,
                evidence_id,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_fingerprint(
                    "DELETE_DRAFT_EVIDENCE", actor.actor_id, draft_id, payload
                ),
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )
        return ReviewMutationResult(draft=draft, evidence=evidence, audit_id=audit_id)

    async def approve(
        self,
        draft_id: str,
        draft_version: int,
        actor: AdminPrincipal,
        reason: str,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        return await self._review(
            draft_id,
            draft_version,
            actor,
            reason,
            ReviewDecision.APPROVED,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )

    async def reject(
        self,
        draft_id: str,
        draft_version: int,
        actor: AdminPrincipal,
        reason: str,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        return await self._review(
            draft_id,
            draft_version,
            actor,
            reason,
            ReviewDecision.REJECTED,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )

    async def _review(
        self,
        draft_id: str,
        draft_version: int,
        actor: AdminPrincipal,
        reason: str,
        decision: ReviewDecision,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> ReviewMutationResult:
        _require_role(actor, "REVIEWER")
        _validate_correlation(request_id, idempotency_key)
        bounded_reason = _reason(reason)
        payload = {
            "draftVersion": draft_version,
            "decision": decision.value,
            "reason": bounded_reason,
        }
        request_hash = request_fingerprint("REVIEW_DRAFT", actor.actor_id, draft_id, payload)
        replay = await self._replay(
            operation="REVIEW_DRAFT",
            actor_id=actor.actor_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        candidate = await self._draft(draft_id)
        candidate.check_version(draft_version)
        if candidate.state is not DraftState.SUBMITTED or candidate.closure_digest is None:
            raise DraftStateConflict()
        if actor.actor_id in {candidate.created_by, candidate.submitted_by}:
            raise admin_forbidden()
        revision_id = _require_revision(candidate, production=self.production)
        requirements: frozenset[EvidenceRequirement] = frozenset()
        if decision is ReviewDecision.APPROVED:
            requirements = await self._requirements(candidate, revision_id)
            evidence = await _dependency(
                self.repository.list_evidence(draft_id, include_deleted=False)
            )
            revision_evidence = tuple(
                item for item in evidence if item.authoring_revision_id == revision_id
            )
            if missing_evidence(requirements, revision_evidence):
                raise EvidenceIncomplete()
        review, draft, audit_id = await _dependency(
            self.repository.review_draft(
                draft_id=draft_id,
                draft_version=draft_version,
                decision=decision.value,
                reason=bounded_reason,
                actor_id=actor.actor_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                now=self.clock(),
                id_factory=self.id_factory,
            )
        )
        return ReviewMutationResult(draft=draft, review=review, audit_id=audit_id)

    async def _requirements(
        self, draft: DraftRecord, revision_id: str
    ) -> frozenset[EvidenceRequirement]:
        revision = await _dependency(self.repository.get_revision(revision_id))
        if revision is None:
            raise CharacterPackInvalid("revision")
        if getattr(revision, "validation_state", None) != "VALIDATED":
            raise CharacterPackInvalid("revision")
        raw_report = getattr(revision, "validation_report", None)
        if not isinstance(raw_report, Mapping):
            raise CharacterPackInvalid("revision")
        try:
            report = ValidationReport.from_dict(raw_report)
        except (KeyError, TypeError, ValueError):
            raise CharacterPackInvalid("revision") from None
        if report.closure_digest != draft.closure_digest:
            raise DraftStateConflict()
        return required_evidence(revision.scope, report)

    async def _draft(self, draft_id: str) -> DraftRecord:
        _validate_identifier(draft_id)
        result = await _dependency(self.repository.get_draft(draft_id))
        if result is None:
            raise DraftNotFound()
        return result

    async def _replay(
        self,
        *,
        operation: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> ReviewMutationResult | None:
        replay = getattr(self.repository, "replay_review_mutation", None)
        if replay is None:
            return None
        return await _dependency(
            replay(
                operation=operation,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
        )


async def _dependency[T](operation) -> T:
    try:
        return await operation
    except AdminApiError:
        raise
    except Exception:
        raise AdminDependencyUnavailable() from None


def _require_revision(draft: DraftRecord, *, production: bool) -> str:
    if draft.authoring_revision_id is None:
        if production:
            raise CharacterPackInvalid("draft")
        raise AdminDependencyUnavailable()
    return draft.authoring_revision_id


def _require_role(actor: AdminPrincipal, role: str) -> None:
    if role not in actor.roles:
        raise admin_forbidden()


def _validate_identifier(value: object) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise admin_input_invalid()
    return value


def _validate_correlation(request_id: str, idempotency_key: str) -> None:
    _validate_identifier(request_id)
    _validate_identifier(idempotency_key)


def _validate_evidence_input(command: EvidenceInput) -> None:
    if not isinstance(command.scenario, str) or _SCENARIO.fullmatch(command.scenario) is None:
        raise admin_input_invalid()
    _validate_identifier(command.model)
    _validate_identifier(command.run_id)
    if not isinstance(command.result, dict) or not isinstance(command.content, dict):
        raise admin_input_invalid()
    if command.scenario == "FULL_JOURNEY" and command.target_chapter_uid is not None:
        raise admin_input_invalid()
    if command.scenario == "FREE_CHAT_BACKGROUND":
        background = command.content.get("background", command.result.get("background"))
        if command.target_chapter_uid is None or not isinstance(background, str) or not background:
            raise admin_input_invalid()


def _reason(value: object) -> str:
    if not isinstance(value, str):
        raise admin_input_invalid()
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= 500 or "\x00" in trimmed:
        raise admin_input_invalid()
    return trimmed


__all__ = [
    "ReviewService",
    "active_evidence_digest",
    "canonical_content_digest",
    "request_fingerprint",
]

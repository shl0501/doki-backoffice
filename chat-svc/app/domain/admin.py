"""Immutable review-control records shared by services and PostgreSQL persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.api.errors import AdminApiError

MAX_DRAFT_VERSION = 2_147_483_647


class DraftState(StrEnum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReviewDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DraftNotFound(AdminApiError):
    def __init__(self) -> None:
        super().__init__("DRAFT_NOT_FOUND", "초안을 찾을 수 없습니다.", False, {}, 404)


class DraftStateConflict(AdminApiError):
    def __init__(self) -> None:
        super().__init__("DRAFT_STATE_CONFLICT", "초안 상태가 충돌합니다.", False, {}, 409)


class DraftReviewConflict(AdminApiError):
    def __init__(self) -> None:
        super().__init__("DRAFT_REVIEW_CONFLICT", "초안 검토 상태가 충돌합니다.", False, {}, 409)


class DraftVersionConflict(AdminApiError):
    def __init__(self, expected: int, current: int) -> None:
        super().__init__(
            "DRAFT_VERSION_CONFLICT",
            "초안 버전이 일치하지 않습니다.",
            False,
            {"expectedDraftVersion": expected, "currentDraftVersion": current},
            409,
        )


class DraftVersionExhausted(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "DRAFT_VERSION_EXHAUSTED", "초안 버전을 더 만들 수 없습니다.", False, {}, 409
        )


class EvidenceIncomplete(AdminApiError):
    def __init__(self) -> None:
        super().__init__("EVIDENCE_INCOMPLETE", "검증 근거가 충분하지 않습니다.", False, {}, 422)


def admin_forbidden() -> AdminApiError:
    return AdminApiError("ADMIN_FORBIDDEN", "이 작업을 수행할 권한이 없습니다.", False, {}, 403)


def admin_input_invalid() -> AdminApiError:
    return AdminApiError("ADMIN_INPUT_INVALID", "입력값이 올바르지 않습니다.", False, {}, 422)


@dataclass(frozen=True, slots=True)
class EvidenceInput:
    scenario: str
    target_chapter_uid: uuid.UUID | None
    model: str
    run_id: str
    result: dict[str, Any]
    content: dict[str, Any]
    content_sha256: str


@dataclass(frozen=True, slots=True)
class DraftEvidence:
    id: str
    draft_id: str
    authoring_revision_id: str
    scenario: str
    target_chapter_uid: uuid.UUID | None
    model: str
    run_id: str
    result: dict[str, Any]
    content: dict[str, Any]
    content_sha256: str
    created_by: str
    created_at: datetime
    deleted_by: str | None = None
    deleted_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.deleted_at is None

    @property
    def passed(self) -> bool:
        checks = self.content.get("checks")
        return (
            set(self.result) == {"schemaVersion", "status"}
            and self.result.get("schemaVersion") == "authoring-evidence-result-v1"
            and self.result.get("status") == "PASS"
            and self.content.get("schemaVersion") == "authoring-evidence-artifact-v1"
            and isinstance(checks, list)
            and bool(checks)
            and all(isinstance(item, dict) and item.get("passed") is True for item in checks)
        )

    @property
    def background(self) -> str | None:
        value = self.content.get("background")
        return value if isinstance(value, str) and value else None

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "draft_id": self.draft_id,
            "authoring_revision_id": self.authoring_revision_id,
            "scenario": self.scenario,
            "target_chapter_uid": self.target_chapter_uid,
            "model": self.model,
            "run_id": self.run_id,
            "result": self.result,
            "content": self.content,
            "content_sha256": self.content_sha256,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "deleted_by": self.deleted_by,
            "deleted_at": self.deleted_at,
        }

    @classmethod
    def from_record(cls, row: Any) -> DraftEvidence:
        return cls(
            id=row["id"],
            draft_id=row["draft_id"],
            authoring_revision_id=row["authoring_revision_id"],
            scenario=row["scenario"],
            target_chapter_uid=row["target_chapter_uid"],
            model=row["model"],
            run_id=row["run_id"],
            result=row["result"],
            content=row["content"],
            content_sha256=row["content_sha256"],
            created_by=row["created_by"],
            created_at=row["created_at"],
            deleted_by=row.get("deleted_by"),
            deleted_at=row.get("deleted_at"),
        )


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    id: str
    draft_id: str
    draft_version: int
    decision: ReviewDecision
    actor_id: str
    artifact_sha256: str
    closure_digest: str
    evidence_digest: str | None
    reason: str
    created_at: datetime

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "draft_id": self.draft_id,
            "draft_version": self.draft_version,
            "decision": self.decision.value,
            "actor_id": self.actor_id,
            "artifact_sha256": self.artifact_sha256,
            "closure_digest": self.closure_digest,
            "evidence_digest": self.evidence_digest,
            "reason": self.reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_record(cls, row: Any) -> ReviewRecord:
        return cls(
            id=row["id"],
            draft_id=row["draft_id"],
            draft_version=row["draft_version"],
            decision=ReviewDecision(row["decision"]),
            actor_id=row["actor_id"],
            artifact_sha256=row["artifact_sha256"],
            closure_digest=row["closure_digest"],
            evidence_digest=row.get("evidence_digest"),
            reason=row["reason"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True, slots=True)
class DraftRecord:
    id: str
    state: DraftState
    draft_version: int
    artifact_uri: str
    artifact_sha256: str
    quest_revision: str
    authoring_revision_id: str | None
    evidence_digest: str | None
    closure_digest: str | None
    closure_report: dict[str, Any] | None
    release_notes: str | None
    created_by: str
    submitted_by: str | None
    created_at: datetime
    updated_at: datetime
    validated_at: datetime | None
    submitted_at: datetime | None

    @property
    def version(self) -> int:
        return self.draft_version

    def check_version(self, expected: int) -> None:
        if self.draft_version != expected:
            raise DraftVersionConflict(expected, self.draft_version)

    def after_evidence_change(self, now: datetime) -> DraftRecord:
        if self.draft_version == MAX_DRAFT_VERSION:
            raise DraftVersionExhausted()
        return replace(
            self,
            state=DraftState.VALIDATED if self.closure_digest is not None else DraftState.DRAFT,
            draft_version=self.draft_version + 1,
            evidence_digest=None,
            submitted_by=None,
            submitted_at=None,
            updated_at=now,
        )

    def with_review(self, review: ReviewRecord, now: datetime) -> DraftRecord:
        state = (
            DraftState.APPROVED
            if review.decision is ReviewDecision.APPROVED
            else DraftState.REJECTED
        )
        return replace(
            self,
            state=state,
            evidence_digest=(
                review.evidence_digest if review.decision is ReviewDecision.APPROVED else None
            ),
            updated_at=now,
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state.value,
            "draft_version": self.draft_version,
            "artifact_uri": self.artifact_uri,
            "artifact_sha256": self.artifact_sha256,
            "quest_revision": self.quest_revision,
            "authoring_revision_id": self.authoring_revision_id,
            "evidence_digest": self.evidence_digest,
            "closure_digest": self.closure_digest,
            "closure_report": self.closure_report,
            "release_notes": self.release_notes,
            "created_by": self.created_by,
            "submitted_by": self.submitted_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "validated_at": self.validated_at,
            "submitted_at": self.submitted_at,
        }

    @classmethod
    def from_record(cls, row: Any) -> DraftRecord:
        return cls(
            id=row["id"],
            state=DraftState(row["state"]),
            draft_version=row["draft_version"],
            artifact_uri=row["artifact_uri"],
            artifact_sha256=row["artifact_sha256"],
            quest_revision=row["quest_revision"],
            authoring_revision_id=row.get("authoring_revision_id"),
            evidence_digest=row.get("evidence_digest"),
            closure_digest=row.get("closure_digest"),
            closure_report=row.get("closure_report"),
            release_notes=row.get("release_notes"),
            created_by=row["created_by"],
            submitted_by=row.get("submitted_by"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            validated_at=row.get("validated_at"),
            submitted_at=row.get("submitted_at"),
        )


@dataclass(frozen=True, slots=True)
class ReviewMutationResult:
    draft: DraftRecord
    review: ReviewRecord | None = None
    evidence: DraftEvidence | None = None
    audit_id: str | None = None


__all__ = [
    "DraftEvidence",
    "DraftNotFound",
    "DraftRecord",
    "DraftReviewConflict",
    "DraftState",
    "DraftStateConflict",
    "DraftVersionConflict",
    "DraftVersionExhausted",
    "EvidenceIncomplete",
    "EvidenceInput",
    "MAX_DRAFT_VERSION",
    "ReviewDecision",
    "ReviewMutationResult",
    "ReviewRecord",
    "admin_forbidden",
    "admin_input_invalid",
]

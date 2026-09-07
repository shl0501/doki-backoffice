"""Strict response and mutation schemas for Admin governance APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.admin import DraftRecord
from app.services.governance import (
    AdminPage,
    AdminRole,
    AuditEvent,
    Principal,
    PrincipalStatus,
)
from app.services.promotions import PromotionRecord


class GovernanceWireModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True, extra="forbid")


class ReasonBody(GovernanceWireModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed or "\x00" in trimmed:
            raise ValueError("invalid reason")
        return trimmed


class GrantRoleBody(ReasonBody):
    role: AdminRole


class DraftSummaryResponse(GovernanceWireModel):
    draft_id: str = Field(serialization_alias="draftId")
    state: str
    draft_version: int = Field(serialization_alias="draftVersion")
    artifact_sha256: str = Field(serialization_alias="artifactSha256")
    quest_revision: str = Field(serialization_alias="questRevision")
    closure_digest: str | None = Field(serialization_alias="closureDigest")
    created_by: str = Field(serialization_alias="createdBy")
    submitted_by: str | None = Field(serialization_alias="submittedBy")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")
    validated_at: datetime | None = Field(serialization_alias="validatedAt")
    submitted_at: datetime | None = Field(serialization_alias="submittedAt")

    @classmethod
    def from_domain(cls, draft: DraftRecord) -> DraftSummaryResponse:
        return cls(
            draft_id=draft.id,
            state=draft.state.value,
            draft_version=draft.draft_version,
            artifact_sha256=draft.artifact_sha256,
            quest_revision=draft.quest_revision,
            closure_digest=draft.closure_digest,
            created_by=draft.created_by,
            submitted_by=draft.submitted_by,
            created_at=draft.created_at,
            updated_at=draft.updated_at,
            validated_at=draft.validated_at,
            submitted_at=draft.submitted_at,
        )


class DraftPageResponse(GovernanceWireModel):
    items: list[DraftSummaryResponse]
    next_cursor: str | None = Field(serialization_alias="nextCursor")

    @classmethod
    def from_domain(cls, page: AdminPage[DraftRecord]) -> DraftPageResponse:
        return cls(
            items=[DraftSummaryResponse.from_domain(item) for item in page.items],
            next_cursor=page.next_cursor,
        )


class PromotionSummaryResponse(GovernanceWireModel):
    promotion_id: str = Field(serialization_alias="promotionId")
    draft_id: str = Field(serialization_alias="draftId")
    draft_version: int = Field(serialization_alias="draftVersion")
    environment: str
    state: str
    actor_id: str = Field(serialization_alias="actorId")
    review_id: str = Field(serialization_alias="reviewId")
    authoring_revision_id: str | None = Field(serialization_alias="authoringRevisionId")
    planned_manifest_hash: str | None = Field(serialization_alias="plannedManifestHash")
    artifact_sha256: str = Field(serialization_alias="artifactSha256")
    closure_digest: str = Field(serialization_alias="closureDigest")
    expected_release_id: str = Field(serialization_alias="expectedReleaseId")
    source_environment: str | None = Field(serialization_alias="sourceEnvironment")
    source_release_id: str | None = Field(serialization_alias="sourceReleaseId")
    target_release_id: str | None = Field(serialization_alias="targetReleaseId")
    verify_status: str | None = Field(serialization_alias="verifyStatus")
    error_code: str | None = Field(serialization_alias="errorCode")
    created_at: datetime = Field(serialization_alias="createdAt")
    completed_at: datetime | None = Field(serialization_alias="completedAt")

    @classmethod
    def from_domain(cls, item: PromotionRecord) -> PromotionSummaryResponse:
        return cls(
            promotion_id=item.id,
            draft_id=item.draft_id,
            draft_version=item.draft_version,
            environment=item.environment,
            state=item.state.value,
            actor_id=item.actor_id,
            review_id=item.review_id,
            authoring_revision_id=item.authoring_revision_id,
            planned_manifest_hash=item.planned_manifest_hash,
            artifact_sha256=item.artifact_sha256,
            closure_digest=item.closure_digest,
            expected_release_id=item.expected_release_id,
            source_environment=item.source_environment,
            source_release_id=item.source_release_id,
            target_release_id=item.target_release_id,
            verify_status=None if item.verify_status is None else item.verify_status.value,
            error_code=item.error_code,
            created_at=item.created_at,
            completed_at=item.completed_at,
        )


class PromotionPageResponse(GovernanceWireModel):
    items: list[PromotionSummaryResponse]
    next_cursor: str | None = Field(serialization_alias="nextCursor")

    @classmethod
    def from_domain(cls, page: AdminPage[PromotionRecord]) -> PromotionPageResponse:
        return cls(
            items=[PromotionSummaryResponse.from_domain(item) for item in page.items],
            next_cursor=page.next_cursor,
        )


class PrincipalResponse(GovernanceWireModel):
    actor_id: str = Field(serialization_alias="actorId")
    status: PrincipalStatus
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")

    @classmethod
    def from_domain(cls, item: Principal) -> PrincipalResponse:
        return cls.model_validate(item)


class PrincipalPageResponse(GovernanceWireModel):
    items: list[PrincipalResponse]
    next_cursor: str | None = Field(serialization_alias="nextCursor")

    @classmethod
    def from_domain(cls, page: AdminPage[Principal]) -> PrincipalPageResponse:
        return cls(
            items=[PrincipalResponse.from_domain(item) for item in page.items],
            next_cursor=page.next_cursor,
        )


class AuditEventResponse(GovernanceWireModel):
    audit_id: str = Field(serialization_alias="auditId")
    actor_id: str = Field(serialization_alias="actorId")
    action: str
    target_type: str = Field(serialization_alias="targetType")
    target_id: str = Field(serialization_alias="targetId")
    request_id: str | None = Field(serialization_alias="requestId")
    idempotency_key: str | None = Field(serialization_alias="idempotencyKey")
    metadata: dict[str, Any]
    created_at: datetime = Field(serialization_alias="createdAt")

    @classmethod
    def from_domain(cls, item: AuditEvent) -> AuditEventResponse:
        return cls(
            audit_id=item.id,
            actor_id=item.actor_id,
            action=item.action,
            target_type=item.target_type,
            target_id=item.target_id,
            request_id=item.request_id,
            idempotency_key=item.idempotency_key,
            metadata=dict(item.metadata),
            created_at=item.created_at,
        )


class AuditPageResponse(GovernanceWireModel):
    items: list[AuditEventResponse]
    next_cursor: str | None = Field(serialization_alias="nextCursor")

    @classmethod
    def from_domain(cls, page: AdminPage[AuditEvent]) -> AuditPageResponse:
        return cls(
            items=[AuditEventResponse.from_domain(item) for item in page.items],
            next_cursor=page.next_cursor,
        )


class RoleChangeResponse(GovernanceWireModel):
    actor_id: str = Field(serialization_alias="actorId")
    role: AdminRole


class PrincipalStatusResponse(GovernanceWireModel):
    actor_id: str = Field(serialization_alias="actorId")
    status: PrincipalStatus


__all__ = [
    "AuditPageResponse",
    "DraftPageResponse",
    "DraftSummaryResponse",
    "GrantRoleBody",
    "PrincipalPageResponse",
    "PrincipalStatusResponse",
    "PromotionPageResponse",
    "ReasonBody",
    "RoleChangeResponse",
]

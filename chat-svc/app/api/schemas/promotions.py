"""Strict wire schemas for immutable content promotions."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.services.platform_sync import PlatformSyncResult
from app.services.promotions import PromotionRecord

_IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$"
_RELEASE_ID = r"^release-[0-9a-f]{32}$"
_ENVIRONMENT = r"^[a-z][a-z0-9-]{0,63}$"
_MAX_VERSION = 2_147_483_647


class PromotionWireModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True, extra="forbid")


class PromotionBody(PromotionWireModel):
    draft_id: str = Field(alias="draftId", pattern=_IDENTIFIER)
    draft_version: int = Field(alias="draftVersion", strict=True, ge=1, le=_MAX_VERSION)
    expected_release_id: str = Field(alias="expectedReleaseId", pattern=_RELEASE_ID)
    source_environment: str | None = Field(
        default=None, alias="sourceEnvironment", pattern=_ENVIRONMENT
    )
    source_release_id: str | None = Field(
        default=None, alias="sourceReleaseId", pattern=_RELEASE_ID
    )


class PromotionResponse(PromotionWireModel):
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
    def from_domain(cls, record: PromotionRecord) -> PromotionResponse:
        return cls(
            promotion_id=record.id,
            draft_id=record.draft_id,
            draft_version=record.draft_version,
            environment=record.environment,
            state=record.state.value,
            actor_id=record.actor_id,
            review_id=record.review_id,
            authoring_revision_id=record.authoring_revision_id,
            planned_manifest_hash=record.planned_manifest_hash,
            artifact_sha256=record.artifact_sha256,
            closure_digest=record.closure_digest,
            expected_release_id=record.expected_release_id,
            source_environment=record.source_environment,
            source_release_id=record.source_release_id,
            target_release_id=record.target_release_id,
            verify_status=None if record.verify_status is None else record.verify_status.value,
            error_code=record.error_code,
            created_at=record.created_at,
            completed_at=record.completed_at,
        )


class ContentHeadResponse(PromotionWireModel):
    release_id: str | None = Field(serialization_alias="releaseId")


class PlatformSyncResponse(PromotionWireModel):
    promotion_id: str = Field(serialization_alias="promotionId")
    state: str
    character_uid: str = Field(serialization_alias="characterUid")
    synced: int
    error_code: str | None = Field(serialization_alias="errorCode")
    synced_at: datetime | None = Field(serialization_alias="syncedAt")

    @classmethod
    def from_domain(cls, result: PlatformSyncResult) -> PlatformSyncResponse:
        return cls(
            promotion_id=result.promotion_id,
            state=result.state.value,
            character_uid=str(result.character_uid),
            synced=result.synced,
            error_code=result.error_code,
            synced_at=result.synced_at,
        )


__all__ = [
    "ContentHeadResponse",
    "PlatformSyncResponse",
    "PromotionBody",
    "PromotionResponse",
]

"""Strict wire schemas for draft validation, evidence, and terminal reviews."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.admin import (
    DraftEvidence,
    DraftRecord,
    EvidenceInput,
    ReviewMutationResult,
    ReviewRecord,
)

_IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$"
_SCENARIO = r"^[A-Z][A-Z0-9_]{0,63}$"
_SHA256 = r"^[0-9a-f]{64}$"
_MAX_VERSION = 2_147_483_647


class ReviewWireModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True, extra="forbid")


class ValidateDraftBody(ReviewWireModel):
    expected_draft_version: int = Field(
        alias="expectedDraftVersion",
        strict=True,
        ge=1,
        le=_MAX_VERSION,
    )


class CreateDraftBody(ReviewWireModel):
    authoring_revision_id: str = Field(
        alias="authoringRevisionId",
        pattern=_IDENTIFIER,
    )
    release_notes: str | None = Field(
        default=None,
        alias="releaseNotes",
        max_length=2000,
    )

    @field_validator("release_notes")
    @classmethod
    def trim_release_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed or "\x00" in trimmed:
            raise ValueError("invalid release notes")
        return trimmed


class DraftVersionBody(ReviewWireModel):
    draft_version: int = Field(
        alias="draftVersion",
        strict=True,
        ge=1,
        le=_MAX_VERSION,
    )


class ReviewDraftBody(DraftVersionBody):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed or "\x00" in trimmed:
            raise ValueError("invalid reason")
        return trimmed


class EvidenceBody(ReviewWireModel):
    scenario: str = Field(pattern=_SCENARIO)
    target_chapter_uid: uuid.UUID | None = Field(alias="targetChapterUid")
    model: str = Field(pattern=_IDENTIFIER)
    run_id: str = Field(alias="runId", pattern=_IDENTIFIER)
    result: dict[str, Any]
    content: dict[str, Any]
    content_sha256: str = Field(alias="contentSha256", pattern=_SHA256)

    def to_domain(self) -> EvidenceInput:
        return EvidenceInput(
            scenario=self.scenario,
            target_chapter_uid=self.target_chapter_uid,
            model=self.model,
            run_id=self.run_id,
            result=self.result,
            content=self.content,
            content_sha256=self.content_sha256,
        )


class EvidenceResponse(ReviewWireModel):
    id: str
    draft_id: str = Field(serialization_alias="draftId")
    authoring_revision_id: str = Field(serialization_alias="authoringRevisionId")
    scenario: str
    target_chapter_uid: uuid.UUID | None = Field(serialization_alias="targetChapterUid")
    model: str
    run_id: str = Field(serialization_alias="runId")
    result: dict[str, Any]
    content: dict[str, Any]
    content_sha256: str = Field(serialization_alias="contentSha256")
    created_by: str = Field(serialization_alias="createdBy")
    created_at: datetime = Field(serialization_alias="createdAt")
    deleted_by: str | None = Field(serialization_alias="deletedBy")
    deleted_at: datetime | None = Field(serialization_alias="deletedAt")

    @classmethod
    def from_domain(cls, evidence: DraftEvidence) -> EvidenceResponse:
        return cls.model_validate(evidence)


class ReviewResponse(ReviewWireModel):
    id: str
    draft_id: str = Field(serialization_alias="draftId")
    draft_version: int = Field(serialization_alias="draftVersion")
    decision: str
    actor_id: str = Field(serialization_alias="actorId")
    artifact_sha256: str = Field(serialization_alias="artifactSha256")
    closure_digest: str = Field(serialization_alias="closureDigest")
    evidence_digest: str | None = Field(serialization_alias="evidenceDigest")
    reason: str
    created_at: datetime = Field(serialization_alias="createdAt")

    @classmethod
    def from_domain(cls, review: ReviewRecord) -> ReviewResponse:
        return cls.model_validate(review)


class DraftMutationResponse(ReviewWireModel):
    draft_id: str = Field(serialization_alias="draftId")
    draft_version: int = Field(serialization_alias="draftVersion")
    state: str
    authoring_revision_id: str | None = Field(serialization_alias="authoringRevisionId")
    artifact_sha256: str = Field(serialization_alias="artifactSha256")
    closure_digest: str | None = Field(serialization_alias="closureDigest")
    closure_report: dict[str, Any] | None = Field(serialization_alias="closureReport")
    evidence_digest: str | None = Field(serialization_alias="evidenceDigest")
    audit_id: str | None = Field(serialization_alias="auditId")
    review: ReviewResponse | None
    evidence: EvidenceResponse | None

    @classmethod
    def from_domain(cls, result: ReviewMutationResult) -> DraftMutationResponse:
        draft: DraftRecord = result.draft
        return cls(
            draft_id=draft.id,
            draft_version=draft.draft_version,
            state=draft.state.value,
            authoring_revision_id=draft.authoring_revision_id,
            artifact_sha256=draft.artifact_sha256,
            closure_digest=draft.closure_digest,
            closure_report=draft.closure_report,
            evidence_digest=draft.evidence_digest,
            audit_id=result.audit_id,
            review=(None if result.review is None else ReviewResponse.from_domain(result.review)),
            evidence=(
                None if result.evidence is None else EvidenceResponse.from_domain(result.evidence)
            ),
        )


class EvidenceListResponse(ReviewWireModel):
    items: list[EvidenceResponse]


__all__ = [
    "CreateDraftBody",
    "DraftMutationResponse",
    "DraftVersionBody",
    "EvidenceBody",
    "EvidenceListResponse",
    "EvidenceResponse",
    "ReviewDraftBody",
    "ValidateDraftBody",
]

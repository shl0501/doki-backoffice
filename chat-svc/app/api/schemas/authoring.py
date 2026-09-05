"""Wire schemas for authoring project and workspace APIs."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.authoring import (
    AuthoringBundle,
    AuthoringDocument,
    AuthoringProject,
    WorkspaceMutation,
)


class AuthoringWireModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True, extra="forbid")


class ChapterSlotResponse(AuthoringWireModel):
    number: int
    chapter_uid: uuid.UUID = Field(serialization_alias="chapterUid")
    mode: str
    entry_stage: str = Field(serialization_alias="entryStage")
    turn_limit: int | None = Field(serialization_alias="turnLimit")
    chapter_slug: str | None = Field(serialization_alias="chapterSlug")


class LedgerSnapshotResponse(AuthoringWireModel):
    platform_character_id: int = Field(serialization_alias="platformCharacterId")
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    is_active: bool = Field(serialization_alias="isActive")
    chat_ready: bool = Field(serialization_alias="chatReady")
    chapter_slots: list[ChapterSlotResponse] = Field(serialization_alias="chapterSlots")


class CreateProjectBody(AuthoringWireModel):
    platform_character_id: int = Field(alias="platformCharacterId", ge=1)


class AuthoringProjectResponse(AuthoringWireModel):
    id: str
    platform_character_id: int = Field(serialization_alias="platformCharacterId")
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    state: str
    workspace_version: int = Field(serialization_alias="workspaceVersion")
    latest_revision_id: str | None = Field(serialization_alias="latestRevisionId")
    created_by: str = Field(serialization_alias="createdBy")
    ledger_snapshot: LedgerSnapshotResponse = Field(serialization_alias="ledgerSnapshot")

    @classmethod
    def from_domain(cls, project: AuthoringProject) -> AuthoringProjectResponse:
        return cls.model_validate(project)


class AuthoringDocumentResponse(AuthoringWireModel):
    project_id: str = Field(serialization_alias="projectId")
    document_type: str = Field(serialization_alias="documentType")
    document_key: str = Field(serialization_alias="documentKey")
    body: dict[str, Any]
    body_sha256: str = Field(serialization_alias="bodySha256")

    @classmethod
    def from_domain(cls, document: AuthoringDocument) -> AuthoringDocumentResponse:
        return cls(
            project_id=document.project_id,
            document_type=document.key.document_type,
            document_key=document.key.document_key,
            body=document.body,
            body_sha256=document.body_sha256,
        )


class PutDocumentBody(AuthoringWireModel):
    body: dict[str, Any]
    expected_workspace_version: int = Field(
        alias="expectedWorkspaceVersion", ge=1, le=2_147_483_647
    )


class DeleteDocumentBody(AuthoringWireModel):
    expected_workspace_version: int = Field(
        alias="expectedWorkspaceVersion", ge=1, le=2_147_483_647
    )


class BundleDocumentBody(AuthoringWireModel):
    document_type: str = Field(alias="documentType", min_length=1, max_length=200)
    document_key: str = Field(alias="documentKey", min_length=1, max_length=200)
    body: dict[str, Any]


class PutBundleBody(AuthoringWireModel):
    documents: list[BundleDocumentBody]
    expected_workspace_version: int = Field(
        alias="expectedWorkspaceVersion", ge=1, le=2_147_483_647
    )


class AuthoringBundleResponse(AuthoringWireModel):
    project_id: str = Field(serialization_alias="projectId")
    workspace_version: int = Field(serialization_alias="workspaceVersion")
    documents: list[AuthoringDocumentResponse]

    @classmethod
    def from_domain(cls, bundle: AuthoringBundle) -> AuthoringBundleResponse:
        return cls(
            project_id=bundle.project_id,
            workspace_version=bundle.workspace_version,
            documents=[AuthoringDocumentResponse.from_domain(doc) for doc in bundle.documents],
        )


class WorkspaceMutationResponse(AuthoringWireModel):
    project_id: str = Field(serialization_alias="projectId")
    workspace_version: int = Field(serialization_alias="workspaceVersion")
    body_sha256: str | None = Field(serialization_alias="bodySha256")

    @classmethod
    def from_domain(cls, mutation: WorkspaceMutation) -> WorkspaceMutationResponse:
        return cls.model_validate(mutation)


__all__ = [
    "AuthoringBundleResponse",
    "AuthoringDocumentResponse",
    "AuthoringProjectResponse",
    "BundleDocumentBody",
    "CreateProjectBody",
    "DeleteDocumentBody",
    "PutBundleBody",
    "PutDocumentBody",
    "WorkspaceMutationResponse",
]

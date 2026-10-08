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
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    DocumentDigestDiff,
    RevisionDiff,
    RevisionDocument,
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
    locale: str = Field(default="ko", pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")


class AuthoringProjectResponse(AuthoringWireModel):
    id: str
    platform_character_id: int = Field(serialization_alias="platformCharacterId")
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    locale: str
    state: str
    workspace_version: int = Field(serialization_alias="workspaceVersion")
    latest_revision_id: str | None = Field(serialization_alias="latestRevisionId")
    created_by: str = Field(serialization_alias="createdBy")
    updated_by: str = Field(serialization_alias="updatedBy")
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


class CreateRevisionBody(AuthoringWireModel):
    change_type: ChangeType = Field(alias="changeType")
    target_key: str | None = Field(alias="targetKey", default=None, min_length=1, max_length=200)


class ChangeScopeResponse(AuthoringWireModel):
    kind: ChangeType
    character_changed: bool = Field(serialization_alias="characterChanged")
    chapter_uids: list[uuid.UUID] = Field(serialization_alias="chapterUids")
    quest_changed: bool = Field(serialization_alias="questChanged")

    @classmethod
    def from_domain(cls, scope: ChangeScope) -> ChangeScopeResponse:
        return cls.model_validate(scope)


class RevisionDocumentDigestResponse(AuthoringWireModel):
    document_type: str = Field(serialization_alias="documentType")
    document_key: str = Field(serialization_alias="documentKey")
    body_sha256: str = Field(serialization_alias="bodySha256")

    @classmethod
    def from_domain(cls, document: RevisionDocument) -> RevisionDocumentDigestResponse:
        return cls(
            document_type=document.key.document_type,
            document_key=document.key.document_key,
            body_sha256=document.body_sha256,
        )


class AuthoringRevisionResponse(AuthoringWireModel):
    id: str
    project_id: str = Field(serialization_alias="projectId")
    revision_number: int = Field(serialization_alias="revisionNumber")
    previous_revision_id: str | None = Field(serialization_alias="previousRevisionId")
    change_type: ChangeType = Field(serialization_alias="changeType")
    target_key: str | None = Field(serialization_alias="targetKey")
    snapshot_digest: str = Field(serialization_alias="snapshotDigest")
    validation_state: str = Field(serialization_alias="validationState")
    validation_report: dict[str, Any] | None = Field(serialization_alias="validationReport")
    created_by: str = Field(serialization_alias="createdBy")
    documents: list[RevisionDocumentDigestResponse]
    scope: ChangeScopeResponse

    @classmethod
    def from_domain(cls, revision: AuthoringRevision) -> AuthoringRevisionResponse:
        return cls(
            id=revision.id,
            project_id=revision.project_id,
            revision_number=revision.revision_number,
            previous_revision_id=revision.previous_revision_id,
            change_type=revision.change_type,
            target_key=revision.target_key,
            snapshot_digest=revision.snapshot_digest,
            validation_state=revision.validation_state,
            validation_report=revision.validation_report,
            created_by=revision.created_by,
            documents=[
                RevisionDocumentDigestResponse.from_domain(document)
                for document in revision.documents
            ],
            scope=ChangeScopeResponse.from_domain(revision.scope),
        )


class DocumentKeyResponse(AuthoringWireModel):
    document_type: str = Field(serialization_alias="documentType")
    document_key: str = Field(serialization_alias="documentKey")

    @classmethod
    def from_domain(cls, key) -> DocumentKeyResponse:
        return cls(document_type=key.document_type, document_key=key.document_key)


class DocumentDigestDiffResponse(DocumentKeyResponse):
    before_sha256: str | None = Field(serialization_alias="beforeSha256")
    after_sha256: str | None = Field(serialization_alias="afterSha256")

    @classmethod
    def from_domain(cls, change: DocumentDigestDiff) -> DocumentDigestDiffResponse:
        return cls(
            document_type=change.key.document_type,
            document_key=change.key.document_key,
            before_sha256=change.before_sha256,
            after_sha256=change.after_sha256,
        )


class RevisionDiffResponse(AuthoringWireModel):
    previous_revision_id: str | None = Field(serialization_alias="previousRevisionId")
    added: list[DocumentKeyResponse]
    changed: list[DocumentKeyResponse]
    removed: list[DocumentKeyResponse]
    scope: ChangeScopeResponse
    changes: list[DocumentDigestDiffResponse]

    @classmethod
    def from_domain(cls, diff: RevisionDiff) -> RevisionDiffResponse:
        return cls(
            previous_revision_id=diff.previous_revision_id,
            added=[DocumentKeyResponse.from_domain(key) for key in diff.added],
            changed=[DocumentKeyResponse.from_domain(key) for key in diff.changed],
            removed=[DocumentKeyResponse.from_domain(key) for key in diff.removed],
            scope=ChangeScopeResponse.from_domain(diff.scope),
            changes=[DocumentDigestDiffResponse.from_domain(item) for item in diff.digest_changes],
        )


__all__ = [
    "AuthoringBundleResponse",
    "AuthoringDocumentResponse",
    "AuthoringProjectResponse",
    "AuthoringRevisionResponse",
    "BundleDocumentBody",
    "CreateProjectBody",
    "CreateRevisionBody",
    "DeleteDocumentBody",
    "PutBundleBody",
    "PutDocumentBody",
    "RevisionDiffResponse",
    "WorkspaceMutationResponse",
]

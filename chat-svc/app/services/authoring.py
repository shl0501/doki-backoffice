"""Authoring workspace orchestration and complete pre-write validation."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

from app.api.auth import AdminPrincipal
from app.domain.authoring import (
    AuthoringBundle,
    AuthoringDocument,
    AuthoringDocumentInvalid,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    DocumentKey,
    PlatformLedgerMismatch,
    WorkspaceMutation,
)


class AuthoringRepository(Protocol):
    async def create_project(
        self, platform_character_id: int, ledger: AuthoringLedger, created_by: str
    ) -> AuthoringProject: ...

    async def list_projects(self) -> list[AuthoringProject]: ...

    async def get_project(self, project_id: str) -> AuthoringProject | None: ...

    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument | None: ...

    async def get_bundle(self, project_id: str) -> list[AuthoringDocument] | None: ...

    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict[str, Any],
        body_sha256: str,
        expected_workspace_version: int,
    ) -> int: ...

    async def delete_document(
        self, project_id: str, key: DocumentKey, expected_workspace_version: int
    ) -> int: ...

    async def put_bundle(
        self,
        project_id: str,
        documents: list[AuthoringDocument],
        expected_workspace_version: int,
    ) -> int: ...


class LedgerClient(Protocol):
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger: ...


class AuthoringService:
    def __init__(self, repository: AuthoringRepository, api_svc: LedgerClient) -> None:
        self.repository = repository
        self.api_svc = api_svc

    async def create_project(
        self, platform_character_id: int, actor: AdminPrincipal | str
    ) -> AuthoringProject:
        ledger = await self.api_svc.get_authoring_ledger(platform_character_id)
        if ledger.platform_character_id != platform_character_id:
            raise PlatformLedgerMismatch()
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        return await self.repository.create_project(platform_character_id, ledger, actor_id)

    async def list_projects(self) -> list[AuthoringProject]:
        return await self.repository.list_projects()

    async def get_project(self, project_id: str) -> AuthoringProject:
        project = await self.repository.get_project(project_id)
        if project is None:
            raise AuthoringProjectNotFound()
        return project

    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument:
        document = await self.repository.get_document(project_id, key)
        if document is None:
            raise AuthoringProjectNotFound()
        return document

    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict[str, Any],
        expected_workspace_version: int,
        actor: AdminPrincipal | str | None = None,
    ) -> WorkspaceMutation:
        del actor
        _ensure_public_key(key)
        digest = canonical_json_sha256(body, key)
        version = await self.repository.put_document(
            project_id, key, body, digest, expected_workspace_version
        )
        return WorkspaceMutation(project_id, version, digest)

    async def delete_document(
        self,
        project_id: str,
        key: DocumentKey,
        expected_workspace_version: int,
        actor: AdminPrincipal | str | None = None,
    ) -> WorkspaceMutation:
        del actor
        _ensure_public_key(key)
        version = await self.repository.delete_document(project_id, key, expected_workspace_version)
        return WorkspaceMutation(project_id, version, None)

    async def get_bundle(self, project_id: str) -> AuthoringBundle:
        project = await self.repository.get_project(project_id)
        if project is None:
            raise AuthoringProjectNotFound()
        documents = await self.repository.get_bundle(project_id)
        if documents is None:
            raise AuthoringProjectNotFound()
        ordered = tuple(
            sorted(
                documents,
                key=lambda item: (item.key.document_type, item.key.document_key),
            )
        )
        return AuthoringBundle(project_id, project.workspace_version, ordered)

    async def put_bundle(
        self,
        project_id: str,
        documents: list[tuple[DocumentKey, dict[str, Any]]],
        expected_workspace_version: int,
        actor: AdminPrincipal | str | None = None,
    ) -> WorkspaceMutation:
        del actor
        validated: list[AuthoringDocument] = []
        keys: set[DocumentKey] = set()
        for key, body in documents:
            _ensure_public_key(key)
            if key in keys:
                raise AuthoringDocumentInvalid(key.document_type, "documentKey")
            keys.add(key)
            digest = canonical_json_sha256(body, key)
            validated.append(AuthoringDocument(project_id, key, body, digest))
        version = await self.repository.put_bundle(
            project_id, validated, expected_workspace_version
        )
        return WorkspaceMutation(project_id, version, None)


def canonical_json_sha256(body: dict[str, Any], key: DocumentKey) -> str:
    if not isinstance(body, dict):
        raise AuthoringDocumentInvalid(key.document_type, "body")
    try:
        canonical = json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        raise AuthoringDocumentInvalid(key.document_type, "body") from None
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ensure_public_key(key: DocumentKey) -> None:
    if key.document_type == "PLATFORM_LEDGER" and key.document_key == "authoritative":
        raise AuthoringDocumentInvalid(key.document_type, "documentType")


__all__ = ["AuthoringService", "canonical_json_sha256"]

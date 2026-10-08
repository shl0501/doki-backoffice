"""Authoring workspace orchestration and complete pre-write validation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable
from typing import Any, Protocol

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringBundle,
    AuthoringDocument,
    AuthoringDocumentInvalid,
    AuthoringLedger,
    AuthoringProject,
    AuthoringProjectNotFound,
    ContentLocaleUnsupported,
    DocumentKey,
    PlatformLedgerMismatch,
    WorkspaceMutation,
)
from app.services.canonical_content import DEFAULT_CONTENT_LOCALE, supported_locale


async def _call_dependency[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except AdminApiError:
        raise
    except Exception:
        raise AdminDependencyUnavailable() from None


class AuthoringRepository(Protocol):
    async def create_project(
        self,
        platform_character_id: int,
        ledger: AuthoringLedger,
        created_by: str,
        *,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> AuthoringProject: ...

    async def list_projects(self) -> list[AuthoringProject]: ...

    async def get_project(self, project_id: str) -> AuthoringProject | None: ...

    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument | None: ...

    async def get_bundle_snapshot(self, project_id: str) -> AuthoringBundle | None: ...

    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict[str, Any],
        body_sha256: str,
        expected_workspace_version: int,
        updated_by: str,
    ) -> int: ...

    async def delete_document(
        self, project_id: str, key: DocumentKey, expected_workspace_version: int, updated_by: str
    ) -> int: ...

    async def put_bundle(
        self,
        project_id: str,
        documents: list[AuthoringDocument],
        expected_workspace_version: int,
        updated_by: str,
    ) -> int: ...


class LedgerClient(Protocol):
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger: ...


class AuthoringService:
    def __init__(self, repository: AuthoringRepository, api_svc: LedgerClient) -> None:
        self.repository = repository
        self.api_svc = api_svc

    async def create_project(
        self,
        platform_character_id: int,
        actor: AdminPrincipal | str,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> AuthoringProject:
        """캐릭터 하나의 한 언어 저작 프로젝트를 연다. 같은 캐릭터라도 언어마다 따로 연다."""

        try:
            supported_locale(locale)
        except ValueError:
            raise ContentLocaleUnsupported() from None
        ledger = await _call_dependency(self.api_svc.get_authoring_ledger(platform_character_id))
        if ledger.platform_character_id != platform_character_id:
            raise PlatformLedgerMismatch()
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        return await _call_dependency(
            self.repository.create_project(platform_character_id, ledger, actor_id, locale=locale)
        )

    async def list_projects(self) -> list[AuthoringProject]:
        return await _call_dependency(self.repository.list_projects())

    async def get_project(self, project_id: str) -> AuthoringProject:
        project = await _call_dependency(self.repository.get_project(project_id))
        if project is None:
            raise AuthoringProjectNotFound()
        return project

    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument:
        document = await _call_dependency(self.repository.get_document(project_id, key))
        if document is None:
            raise AuthoringProjectNotFound()
        return document

    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict[str, Any],
        expected_workspace_version: int,
        actor: AdminPrincipal | str,
    ) -> WorkspaceMutation:
        _ensure_public_key(key)
        digest = canonical_json_sha256(body, key)
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        version = await _call_dependency(
            self.repository.put_document(
                project_id, key, body, digest, expected_workspace_version, actor_id
            )
        )
        return WorkspaceMutation(project_id, version, digest)

    async def delete_document(
        self,
        project_id: str,
        key: DocumentKey,
        expected_workspace_version: int,
        actor: AdminPrincipal | str,
    ) -> WorkspaceMutation:
        _ensure_public_key(key)
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        version = await _call_dependency(
            self.repository.delete_document(project_id, key, expected_workspace_version, actor_id)
        )
        return WorkspaceMutation(project_id, version, None)

    async def get_bundle(self, project_id: str) -> AuthoringBundle:
        bundle = await _call_dependency(self.repository.get_bundle_snapshot(project_id))
        if bundle is None:
            raise AuthoringProjectNotFound()
        ordered_documents = tuple(
            sorted(
                bundle.documents,
                key=lambda item: (item.key.document_type, item.key.document_key),
            )
        )
        return AuthoringBundle(project_id, bundle.workspace_version, ordered_documents)

    async def put_bundle(
        self,
        project_id: str,
        documents: list[tuple[DocumentKey, dict[str, Any]]],
        expected_workspace_version: int,
        actor: AdminPrincipal | str,
    ) -> WorkspaceMutation:
        validated: list[AuthoringDocument] = []
        keys: set[DocumentKey] = set()
        for key, body in documents:
            _ensure_public_key(key)
            if key in keys:
                raise AuthoringDocumentInvalid(key.document_type, "documentKey")
            keys.add(key)
            digest = canonical_json_sha256(body, key)
            validated.append(AuthoringDocument(project_id, key, body, digest))
        actor_id = actor.actor_id if isinstance(actor, AdminPrincipal) else actor
        version = await _call_dependency(
            self.repository.put_bundle(project_id, validated, expected_workspace_version, actor_id)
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

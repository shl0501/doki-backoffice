"""Authoring project, document, and atomic bundle routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header, Request, status

from app.api.auth import (
    AdminPrincipal,
    bearer_token,
    require_roles,
    verify_bearer_token,
)
from app.api.schemas.authoring import (
    AuthoringBundleResponse,
    AuthoringDocumentResponse,
    AuthoringProjectResponse,
    AuthoringRevisionResponse,
    CreateProjectBody,
    CreateRevisionBody,
    DeleteDocumentBody,
    PutBundleBody,
    PutDocumentBody,
    RevisionDiffResponse,
    WorkspaceMutationResponse,
)
from app.clients.api_svc import ApiSvcClient
from app.db.repository import SqlAuthoringRepository
from app.domain.authoring import DocumentKey
from app.services.authoring import AuthoringService
from app.services.revisions import RevisionService

router = APIRouter(prefix="/admin/v1/authoring", tags=["authoring"])


async def authenticated_principal(
    request: Request,
    token: Annotated[str, Depends(bearer_token)],
    header_actor_id: Annotated[str, Header(alias="X-Admin-Actor-Id")],
) -> AdminPrincipal:
    settings = request.app.state.settings
    async with request.app.state.database_engines.admin.connect() as connection:
        return await verify_bearer_token(token, settings.jwt_secret, header_actor_id, connection)


async def require_author(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, "AUTHOR")
    return principal


def get_authoring_service(request: Request) -> AuthoringService:
    service = getattr(request.app.state, "authoring_service", None)
    if service is not None:
        return service
    settings = request.app.state.settings
    return AuthoringService(
        repository=SqlAuthoringRepository(request.app.state.database_engines.admin),
        api_svc=ApiSvcClient(settings.api_svc_base_url, settings.api_svc_admin_token),
    )


def get_revision_service(request: Request) -> RevisionService:
    service = getattr(request.app.state, "revision_service", None)
    if service is not None:
        return service
    settings = request.app.state.settings
    return RevisionService(
        repository=SqlAuthoringRepository(request.app.state.database_engines.admin),
        api_svc=ApiSvcClient(settings.api_svc_base_url, settings.api_svc_admin_token),
    )


@router.post(
    "/projects",
    response_model=AuthoringProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project(
    body: CreateProjectBody,
    actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> AuthoringProjectResponse:
    project = await service.create_project(body.platform_character_id, actor, body.locale)
    return AuthoringProjectResponse.from_domain(project)


@router.get("/projects", response_model=list[AuthoringProjectResponse])
async def list_projects(
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> list[AuthoringProjectResponse]:
    return [AuthoringProjectResponse.from_domain(item) for item in await service.list_projects()]


@router.get("/projects/{project_id}", response_model=AuthoringProjectResponse)
async def get_project(
    project_id: str,
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> AuthoringProjectResponse:
    return AuthoringProjectResponse.from_domain(await service.get_project(project_id))


@router.get(
    "/projects/{project_id}/documents/{document_type}/{document_key}",
    response_model=AuthoringDocumentResponse,
)
async def get_document(
    project_id: str,
    document_type: str,
    document_key: str,
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> AuthoringDocumentResponse:
    document = await service.get_document(project_id, DocumentKey(document_type, document_key))
    return AuthoringDocumentResponse.from_domain(document)


@router.put(
    "/projects/{project_id}/documents/{document_type}/{document_key}",
    response_model=WorkspaceMutationResponse,
)
async def put_document(
    project_id: str,
    document_type: str,
    document_key: str,
    body: PutDocumentBody,
    actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> WorkspaceMutationResponse:
    mutation = await service.put_document(
        project_id,
        DocumentKey(document_type, document_key),
        body.body,
        body.expected_workspace_version,
        actor,
    )
    return WorkspaceMutationResponse.from_domain(mutation)


@router.delete(
    "/projects/{project_id}/documents/{document_type}/{document_key}",
    response_model=WorkspaceMutationResponse,
)
async def delete_document(
    project_id: str,
    document_type: str,
    document_key: str,
    body: Annotated[DeleteDocumentBody, Body()],
    actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> WorkspaceMutationResponse:
    mutation = await service.delete_document(
        project_id,
        DocumentKey(document_type, document_key),
        body.expected_workspace_version,
        actor,
    )
    return WorkspaceMutationResponse.from_domain(mutation)


@router.get("/projects/{project_id}/bundle", response_model=AuthoringBundleResponse)
async def get_bundle(
    project_id: str,
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> AuthoringBundleResponse:
    return AuthoringBundleResponse.from_domain(await service.get_bundle(project_id))


@router.put("/projects/{project_id}/bundle", response_model=WorkspaceMutationResponse)
async def put_bundle(
    project_id: str,
    body: PutBundleBody,
    actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[AuthoringService, Depends(get_authoring_service)],
) -> WorkspaceMutationResponse:
    documents = [
        (DocumentKey(item.document_type, item.document_key), item.body) for item in body.documents
    ]
    mutation = await service.put_bundle(
        project_id, documents, body.expected_workspace_version, actor
    )
    return WorkspaceMutationResponse.from_domain(mutation)


@router.post(
    "/projects/{project_id}/revisions",
    response_model=AuthoringRevisionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_revision(
    project_id: str,
    body: CreateRevisionBody,
    actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[RevisionService, Depends(get_revision_service)],
) -> AuthoringRevisionResponse:
    revision = await service.create_revision(project_id, body.change_type, body.target_key, actor)
    return AuthoringRevisionResponse.from_domain(revision)


@router.get("/revisions/{revision_id}", response_model=AuthoringRevisionResponse)
async def get_revision(
    revision_id: str,
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[RevisionService, Depends(get_revision_service)],
) -> AuthoringRevisionResponse:
    return AuthoringRevisionResponse.from_domain(await service.get_revision(revision_id))


@router.get("/revisions/{revision_id}/diff", response_model=RevisionDiffResponse)
async def diff_revision(
    revision_id: str,
    _actor: Annotated[AdminPrincipal, Depends(require_author)],
    service: Annotated[RevisionService, Depends(get_revision_service)],
) -> RevisionDiffResponse:
    return RevisionDiffResponse.from_domain(await service.diff_revision(revision_id))


__all__ = ["get_authoring_service", "get_revision_service", "require_author", "router"]

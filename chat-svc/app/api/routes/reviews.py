"""Draft validation, evidence, submission, and review endpoints."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.auth import AdminPrincipal, require_roles
from app.api.routes.authoring import authenticated_principal
from app.api.schemas.reviews import (
    CreateDraftBody,
    DraftMutationResponse,
    DraftVersionBody,
    EvidenceBody,
    EvidenceListResponse,
    EvidenceResponse,
    ReviewDraftBody,
    ValidateDraftBody,
)
from app.clients.api_svc import ApiSvcClient
from app.db.repository import SqlAuthoringRepository
from app.services.reviews import ReviewService
from app.services.validation import ValidationService

router = APIRouter(prefix="/admin/v1/drafts", tags=["draft-reviews"])


@dataclass(frozen=True, slots=True)
class MutationHeaders:
    request_id: str
    idempotency_key: str


async def require_draft_author(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, "AUTHOR")
    return principal


async def require_reviewer(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, "REVIEWER")
    return principal


async def require_draft_reader(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, "AUTHOR", "REVIEWER")
    return principal


def mutation_headers(
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=200),
    ],
    request_id: Annotated[
        str | None,
        Header(alias="X-Request-Id", min_length=1, max_length=200),
    ] = None,
) -> MutationHeaders:
    return MutationHeaders(
        request_id=request_id or f"request_{uuid.uuid4().hex}",
        idempotency_key=idempotency_key,
    )


def get_review_service(request: Request) -> ReviewService:
    service = getattr(request.app.state, "review_service", None)
    if service is not None:
        return service
    settings = request.app.state.settings
    repository = SqlAuthoringRepository(request.app.state.database_engines.admin)
    api_svc = ApiSvcClient(settings.api_svc_base_url, settings.api_svc_admin_token)
    return ReviewService(
        repository,
        ValidationService(repository, api_svc),
        production=not settings.debug,
    )


@router.post("", response_model=DraftMutationResponse, status_code=status.HTTP_201_CREATED)
async def create_draft(
    body: CreateDraftBody,
    actor: Annotated[AdminPrincipal, Depends(require_draft_author)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.create_draft(
        body.authoring_revision_id,
        body.release_notes,
        actor,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.post("/{draft_id}/validate", response_model=DraftMutationResponse)
async def validate_draft(
    draft_id: str,
    body: ValidateDraftBody,
    actor: Annotated[AdminPrincipal, Depends(require_draft_author)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.validate_draft(
        draft_id,
        body.expected_draft_version,
        actor,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.post("/{draft_id}/submit", response_model=DraftMutationResponse)
async def submit_draft(
    draft_id: str,
    body: DraftVersionBody,
    actor: Annotated[AdminPrincipal, Depends(require_draft_author)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.submit(
        draft_id,
        body.draft_version,
        actor,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.post("/{draft_id}/approve", response_model=DraftMutationResponse)
async def approve_draft(
    draft_id: str,
    body: ReviewDraftBody,
    actor: Annotated[AdminPrincipal, Depends(require_reviewer)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.approve(
        draft_id,
        body.draft_version,
        actor,
        body.reason,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.post("/{draft_id}/reject", response_model=DraftMutationResponse)
async def reject_draft(
    draft_id: str,
    body: ReviewDraftBody,
    actor: Annotated[AdminPrincipal, Depends(require_reviewer)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.reject(
        draft_id,
        body.draft_version,
        actor,
        body.reason,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.post(
    "/{draft_id}/evidence",
    response_model=DraftMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_evidence(
    draft_id: str,
    body: EvidenceBody,
    actor: Annotated[AdminPrincipal, Depends(require_draft_author)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.add_evidence(
        draft_id,
        body.to_domain(),
        actor,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


@router.get("/{draft_id}/evidence", response_model=EvidenceListResponse)
async def list_evidence(
    draft_id: str,
    actor: Annotated[AdminPrincipal, Depends(require_draft_reader)],
    service: Annotated[ReviewService, Depends(get_review_service)],
    include_deleted: Annotated[bool, Query(alias="includeDeleted")] = False,
) -> EvidenceListResponse:
    items = await service.list_evidence(
        draft_id,
        actor,
        include_deleted=include_deleted,
    )
    return EvidenceListResponse(items=[EvidenceResponse.from_domain(item) for item in items])


@router.delete(
    "/{draft_id}/evidence/{evidence_id}",
    response_model=DraftMutationResponse,
)
async def delete_evidence(
    draft_id: str,
    evidence_id: str,
    actor: Annotated[AdminPrincipal, Depends(require_draft_author)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> DraftMutationResponse:
    result = await service.delete_evidence(
        draft_id,
        evidence_id,
        actor,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return DraftMutationResponse.from_domain(result)


__all__ = ["get_review_service", "require_draft_author", "require_reviewer", "router"]

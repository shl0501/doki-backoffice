"""Admin governance routes transferred from the chat runtime."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from app.api.auth import AdminPrincipal, require_roles
from app.api.routes.authoring import authenticated_principal
from app.api.routes.reviews import MutationHeaders, mutation_headers
from app.api.schemas.governance import (
    AuditPageResponse,
    DraftPageResponse,
    DraftSummaryResponse,
    GrantRoleBody,
    PrincipalPageResponse,
    PrincipalStatusResponse,
    PromotionPageResponse,
    ReasonBody,
    RoleChangeResponse,
)
from app.db.governance_repository import SqlGovernanceRepository
from app.services.governance import (
    AdminRole,
    AuditFilters,
    GovernanceService,
    PrincipalStatus,
)

router = APIRouter(prefix="/admin/v1", tags=["governance"])
IdentifierPath = Annotated[
    str,
    Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"),
]


async def require_owner(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, AdminRole.OWNER.value)
    return principal


def get_governance_service(request: Request) -> GovernanceService:
    service = getattr(request.app.state, "governance_service", None)
    if service is not None:
        return service
    return GovernanceService(SqlGovernanceRepository(request.app.state.database_engines.admin))


@router.get("/drafts", response_model=DraftPageResponse)
async def list_drafts(
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> DraftPageResponse:
    page = await service.list_drafts(actor, limit=limit, before=before)
    return DraftPageResponse.from_domain(page)


@router.get("/drafts/{draft_id}", response_model=DraftSummaryResponse)
async def get_draft(
    draft_id: IdentifierPath,
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> DraftSummaryResponse:
    return DraftSummaryResponse.from_domain(await service.get_draft(actor, draft_id))


@router.get("/promotions", response_model=PromotionPageResponse)
async def list_promotions(
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> PromotionPageResponse:
    page = await service.list_promotions(actor, limit=limit, before=before)
    return PromotionPageResponse.from_domain(page)


@router.get("/rbac/principals", response_model=PrincipalPageResponse)
async def list_principals(
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> PrincipalPageResponse:
    page = await service.list_principals(actor, limit=limit, before=before)
    return PrincipalPageResponse.from_domain(page)


@router.post("/rbac/principals/{actor_id}/roles", response_model=RoleChangeResponse)
async def grant_role(
    actor_id: IdentifierPath,
    body: GrantRoleBody,
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> RoleChangeResponse:
    result = await service.grant_role(
        actor,
        target_actor_id=actor_id,
        role=body.role,
        reason=body.reason,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return RoleChangeResponse(actor_id=result.actor_id, role=result.role)


@router.delete(
    "/rbac/principals/{actor_id}/roles/{role}",
    response_model=RoleChangeResponse,
)
async def revoke_role(
    actor_id: IdentifierPath,
    role: AdminRole,
    body: ReasonBody,
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> RoleChangeResponse:
    result = await service.revoke_role(
        actor,
        target_actor_id=actor_id,
        role=role,
        reason=body.reason,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return RoleChangeResponse(actor_id=result.actor_id, role=result.role)


async def _change_status(
    *,
    actor_id: str,
    body: ReasonBody,
    actor: AdminPrincipal,
    headers: MutationHeaders,
    service: GovernanceService,
    status: PrincipalStatus,
) -> PrincipalStatusResponse:
    result = await service.change_principal_status(
        actor,
        target_actor_id=actor_id,
        status=status,
        reason=body.reason,
        request_id=headers.request_id,
        idempotency_key=headers.idempotency_key,
    )
    return PrincipalStatusResponse(actor_id=result.actor_id, status=result.status)


@router.post(
    "/rbac/principals/{actor_id}/activate",
    response_model=PrincipalStatusResponse,
)
async def activate_principal(
    actor_id: IdentifierPath,
    body: ReasonBody,
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> PrincipalStatusResponse:
    return await _change_status(
        actor_id=actor_id,
        body=body,
        actor=actor,
        headers=headers,
        service=service,
        status=PrincipalStatus.ACTIVE,
    )


@router.post(
    "/rbac/principals/{actor_id}/deactivate",
    response_model=PrincipalStatusResponse,
)
async def deactivate_principal(
    actor_id: IdentifierPath,
    body: ReasonBody,
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> PrincipalStatusResponse:
    return await _change_status(
        actor_id=actor_id,
        body=body,
        actor=actor,
        headers=headers,
        service=service,
        status=PrincipalStatus.INACTIVE,
    )


@router.get("/audit", response_model=AuditPageResponse)
async def list_audit(
    actor: Annotated[AdminPrincipal, Depends(require_owner)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    actor_id: Annotated[
        str | None,
        Query(
            alias="actorId",
            min_length=1,
            max_length=128,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
        ),
    ] = None,
    action: Annotated[
        str | None,
        Query(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"),
    ] = None,
    target_type: Annotated[
        str | None,
        Query(
            alias="targetType",
            min_length=1,
            max_length=128,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
        ),
    ] = None,
    target_id: Annotated[
        str | None,
        Query(
            alias="targetId",
            min_length=1,
            max_length=128,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> AuditPageResponse:
    page = await service.list_audit(
        actor,
        AuditFilters(actor_id, action, target_type, target_id),
        limit=limit,
        before=before,
    )
    return AuditPageResponse.from_domain(page)


__all__ = ["get_governance_service", "require_owner", "router"]

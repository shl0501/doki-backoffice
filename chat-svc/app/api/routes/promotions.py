"""Immutable content promotion and recovery endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.api.auth import AdminPrincipal, require_roles
from app.api.routes.authoring import authenticated_principal
from app.api.routes.reviews import MutationHeaders, mutation_headers
from app.api.schemas.promotions import (
    ContentHeadResponse,
    PlatformSyncResponse,
    PromotionBody,
    PromotionResponse,
)
from app.clients.api_svc import ApiSvcClient
from app.db.publisher import OverlayPublisher
from app.domain.admin import admin_input_invalid
from app.services.platform_sync import PlatformSyncService
from app.services.promotions import PromotionCommand, PromotionService

router = APIRouter(prefix="/admin/v1", tags=["promotions"])


async def require_promoter(
    principal: Annotated[AdminPrincipal, Depends(authenticated_principal)],
) -> AdminPrincipal:
    require_roles(principal, "PROMOTER", "PRODUCTION_PUBLISHER")
    return principal


def get_promotion_service(request: Request) -> PromotionService:
    service = getattr(request.app.state, "promotion_service", None)
    if service is not None:
        return service
    # Imported lazily so application assembly remains acyclic.
    from app.db.promotion_repository import SqlPromotionRepository

    engines = request.app.state.database_engines
    return PromotionService(
        SqlPromotionRepository(engines.admin),
        OverlayPublisher(engines.content),
        content_environment=request.app.state.settings.content_environment,
    )


def get_platform_sync_service(request: Request) -> PlatformSyncService:
    service = getattr(request.app.state, "platform_sync_service", None)
    if service is not None:
        return service
    from app.db.repository import SqlPlatformSyncRepository

    settings = request.app.state.settings
    return PlatformSyncService(
        SqlPlatformSyncRepository(request.app.state.database_engines.admin),
        ApiSvcClient(settings.api_svc_base_url, settings.api_svc_admin_token),
    )


@router.post(
    "/environments/{environment}/promotions",
    response_model=PromotionResponse,
)
async def promote_draft(
    environment: Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{0,63}$")],
    body: PromotionBody,
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[PromotionService, Depends(get_promotion_service)],
) -> PromotionResponse:
    try:
        command = PromotionCommand(
            environment=environment,
            draft_id=body.draft_id,
            draft_version=body.draft_version,
            expected_release_id=body.expected_release_id,
            source_environment=body.source_environment,
            source_release_id=body.source_release_id,
            request_id=headers.request_id,
        )
    except ValueError:
        raise admin_input_invalid() from None
    return PromotionResponse.from_domain(
        await service.promote(command, actor, headers.idempotency_key)
    )


@router.get("/promotions/{promotion_id}", response_model=PromotionResponse)
async def get_promotion(
    promotion_id: str,
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    service: Annotated[PromotionService, Depends(get_promotion_service)],
) -> PromotionResponse:
    return PromotionResponse.from_domain(await service.get(promotion_id, actor))


@router.post("/promotions/{promotion_id}/reconcile", response_model=PromotionResponse)
async def reconcile_promotion(
    promotion_id: str,
    actor: Annotated[AdminPrincipal, Depends(require_promoter)],
    service: Annotated[PromotionService, Depends(get_promotion_service)],
) -> PromotionResponse:
    return PromotionResponse.from_domain(await service.reconcile(promotion_id, actor))


@router.post(
    "/promotions/{promotion_id}/platform-sync",
    response_model=PlatformSyncResponse,
)
async def sync_promotion_to_platform(
    promotion_id: str,
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    headers: Annotated[MutationHeaders, Depends(mutation_headers)],
    service: Annotated[PlatformSyncService, Depends(get_platform_sync_service)],
) -> PlatformSyncResponse:
    result = await service.sync_platform(
        promotion_id,
        actor,
        headers.idempotency_key,
        request_id=headers.request_id,
    )
    return PlatformSyncResponse.from_domain(result)


@router.get("/content/head", response_model=ContentHeadResponse)
async def get_content_head(
    actor: Annotated[AdminPrincipal, Depends(authenticated_principal)],
    service: Annotated[PromotionService, Depends(get_promotion_service)],
) -> ContentHeadResponse:
    return ContentHeadResponse(release_id=await service.content_head(actor))


__all__ = [
    "get_platform_sync_service",
    "get_promotion_service",
    "require_promoter",
    "router",
]

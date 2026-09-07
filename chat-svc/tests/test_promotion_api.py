from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.api.auth import AdminPrincipal, require_roles
from app.api.routes.authoring import authenticated_principal
from app.api.routes.promotions import get_promotion_service
from app.config import Settings
from app.db.publisher import ContentReleaseHeadConflict
from app.main import create_app
from app.services.promotions import PromotionRecord, PromotionService, PromotionState, VerifyStatus

HEAD = "release-11111111111111111111111111111111"
TARGET = "release-22222222222222222222222222222222"
NOW = datetime(2026, 9, 5, tzinfo=UTC)


def published() -> PromotionRecord:
    return PromotionRecord(
        id="promotion-1",
        draft_id="draft-1",
        draft_version=3,
        environment="staging",
        state=PromotionState.PUBLISHED,
        actor_id="promoter",
        review_id="review-1",
        authoring_revision_id="revision-1",
        planned_manifest_hash="c" * 64,
        artifact_sha256="a" * 64,
        closure_digest="b" * 64,
        expected_release_id=HEAD,
        source_environment=None,
        source_release_id=None,
        target_release_id=TARGET,
        verify_status=VerifyStatus.PASSED,
        error_code=None,
        created_at=NOW,
        completed_at=NOW,
    )


class FakePromotionService:
    def __init__(self) -> None:
        self.calls = []

    async def promote(self, command, actor, idempotency_key):
        self.calls.append(("promote", command, actor.actor_id, idempotency_key))
        return published()

    async def get(self, promotion_id, actor):
        self.calls.append(("get", promotion_id, actor.actor_id))
        return published()

    async def reconcile(self, promotion_id, actor):
        self.calls.append(("reconcile", promotion_id, actor.actor_id))
        return published()

    async def content_head(self, actor):
        self.calls.append(("head", actor.actor_id))
        return HEAD


@pytest.fixture
def app():
    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="https://api.internal",
        api_svc_admin_token="secret",
        debug=True,
    )
    application = create_app(settings, check_schema_on_startup=False)
    service = FakePromotionService()
    application.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "promoter", frozenset({"PROMOTER"})
    )
    application.dependency_overrides[get_promotion_service] = lambda: service
    application.state.promotion_service = service
    return application


@pytest.mark.asyncio
async def test_promotion_route_contract_requires_expected_head_and_idempotency(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-1", "X-Request-Id": "request-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 200
    assert response.json() == {
        "promotionId": "promotion-1",
        "draftId": "draft-1",
        "draftVersion": 3,
        "environment": "staging",
        "state": "PUBLISHED",
        "actorId": "promoter",
        "reviewId": "review-1",
        "authoringRevisionId": "revision-1",
        "plannedManifestHash": "c" * 64,
        "artifactSha256": "a" * 64,
        "closureDigest": "b" * 64,
        "expectedReleaseId": HEAD,
        "sourceEnvironment": None,
        "sourceReleaseId": None,
        "targetReleaseId": TARGET,
        "verifyStatus": "PASSED",
        "errorCode": None,
        "createdAt": "2026-09-05T00:00:00Z",
        "completedAt": "2026-09-05T00:00:00Z",
    }


@pytest.mark.asyncio
async def test_promotion_mutation_rejects_missing_expected_release_id(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-1"},
            json={"draftId": "draft-1", "draftVersion": 3},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_head_get_and_reconcile_routes_are_registered(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        head = await client.get("/admin/v1/content/head")
        reconcile = await client.post("/admin/v1/promotions/promotion-1/reconcile")
        detail = await client.get("/admin/v1/promotions/promotion-1")

    assert head.status_code == 200
    assert head.json() == {"releaseId": HEAD}
    assert reconcile.status_code == 200
    assert detail.status_code == 200


@pytest.mark.asyncio
async def test_promotion_route_requires_promoter_role(app):
    app.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "reviewer", frozenset({"REVIEWER"})
    )
    service = app.state.promotion_service

    async def role_checked_promote(command, actor, idempotency_key):
        require_roles(actor, "PROMOTER")

    service.promote = role_checked_promote
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_FORBIDDEN"


@pytest.mark.asyncio
async def test_promotion_route_allows_service_to_replay_after_role_revocation(app):
    app.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "promoter", frozenset()
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "PUBLISHED"


@pytest.mark.asyncio
async def test_production_promotion_requires_complete_source_lineage(app):
    app.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "production-publisher", frozenset({"PRODUCTION_PUBLISHER"})
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/production/promotions",
            headers={"Idempotency-Key": "publish-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_route_cannot_use_staging_path_policy_for_production_content(app):
    class NeverRepository:
        async def resolve_promotion(self, **values):
            raise AssertionError("admin repository must not be reached")

    class NeverPublisher:
        async def plan(self, revision, expected_release_id):
            raise AssertionError("content publisher must not be reached")

    service = PromotionService(
        NeverRepository(), NeverPublisher(), content_environment="production"
    )
    app.dependency_overrides[get_promotion_service] = lambda: service
    app.state.promotion_service = service
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-bypass-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "PROMOTION_INTENT_CONFLICT",
            "message": "배포 요청이 충돌합니다.",
            "retryable": False,
            "details": {},
        }
    }


@pytest.mark.asyncio
async def test_promotion_conflict_uses_safe_error_contract(app):
    service = app.state.promotion_service

    async def conflict(command, actor, idempotency_key):
        raise ContentReleaseHeadConflict(command.expected_release_id, TARGET)

    service.promote = conflict
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/environments/staging/promotions",
            headers={"Idempotency-Key": "publish-1"},
            json={"draftId": "draft-1", "draftVersion": 3, "expectedReleaseId": HEAD},
        )

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "CONTENT_RELEASE_HEAD_CONFLICT",
            "message": "콘텐츠 릴리스가 변경되었습니다.",
            "retryable": False,
            "details": {"expectedReleaseId": HEAD, "currentReleaseId": TARGET},
        }
    }

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.api.auth import AdminPrincipal
from app.api.routes.authoring import authenticated_principal
from app.api.routes.governance import get_governance_service
from app.config import Settings
from app.domain.admin import DraftRecord, DraftState
from app.main import create_app
from app.services.governance import (
    AdminPage,
    AdminRole,
    AuditEvent,
    Principal,
    PrincipalStatus,
    PrincipalStatusResult,
    RoleChangeResult,
)
from app.services.promotions import PromotionRecord, PromotionState, VerifyStatus

NOW = datetime(2026, 9, 5, tzinfo=UTC)


def _draft() -> DraftRecord:
    return DraftRecord(
        id="draft-1",
        state=DraftState.APPROVED,
        draft_version=3,
        artifact_uri="authoring://revision-1",
        artifact_sha256="a" * 64,
        quest_revision="quest-r1",
        authoring_revision_id="revision-1",
        evidence_digest="b" * 64,
        closure_digest="c" * 64,
        closure_report=None,
        release_notes=None,
        created_by="author-1",
        submitted_by="author-1",
        created_at=NOW,
        updated_at=NOW,
        validated_at=NOW,
        submitted_at=NOW,
    )


def _promotion() -> PromotionRecord:
    return PromotionRecord(
        id="promotion-1",
        draft_id="draft-1",
        draft_version=3,
        environment="staging",
        state=PromotionState.PUBLISHED,
        actor_id="promoter-1",
        review_id="review-1",
        authoring_revision_id="revision-1",
        planned_manifest_hash="d" * 64,
        artifact_sha256="a" * 64,
        closure_digest="c" * 64,
        expected_release_id="release-" + "1" * 32,
        source_environment=None,
        source_release_id=None,
        target_release_id="release-" + "2" * 32,
        verify_status=VerifyStatus.PASSED,
        error_code=None,
        created_at=NOW,
        completed_at=NOW,
    )


class FakeGovernanceService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def list_drafts(self, actor, *, limit=20, before=None):
        self.calls.append(("list_drafts", actor.actor_id, limit, before))
        return AdminPage((_draft(),), "next-drafts")

    async def get_draft(self, actor, draft_id):
        self.calls.append(("get_draft", actor.actor_id, draft_id))
        return _draft()

    async def list_promotions(self, actor, *, limit=20, before=None):
        self.calls.append(("list_promotions", actor.actor_id, limit, before))
        return AdminPage((_promotion(),), None)

    async def list_principals(self, actor, *, limit=20, before=None):
        self.calls.append(("list_principals", actor.actor_id, limit, before))
        return AdminPage((Principal("owner-1", PrincipalStatus.ACTIVE, NOW, NOW),), None)

    async def list_audit(self, actor, filters, *, limit=20, before=None):
        self.calls.append(("list_audit", actor.actor_id, filters, limit, before))
        return AdminPage(
            (
                AuditEvent(
                    "audit-1",
                    "owner-1",
                    "ROLE_GRANTED",
                    "PRINCIPAL",
                    "author-1",
                    "request-1",
                    "key-1",
                    {"actorId": "author-1", "role": "AUTHOR"},
                    NOW,
                ),
            ),
            None,
        )

    async def grant_role(self, actor, **values):
        self.calls.append(("grant_role", actor.actor_id, values))
        return RoleChangeResult(values["target_actor_id"], values["role"])

    async def revoke_role(self, actor, **values):
        self.calls.append(("revoke_role", actor.actor_id, values))
        return RoleChangeResult(values["target_actor_id"], values["role"])

    async def change_principal_status(self, actor, **values):
        self.calls.append(("change_status", actor.actor_id, values))
        return PrincipalStatusResult(values["target_actor_id"], values["status"])


@pytest.fixture
def application():
    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="https://api.internal",
        api_svc_admin_token="secret",
        debug=True,
    )
    app = create_app(settings, check_schema_on_startup=False)
    service = FakeGovernanceService()
    app.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "owner-1", frozenset({"OWNER"})
    )
    app.dependency_overrides[get_governance_service] = lambda: service
    app.state.governance_service = service
    return app


@pytest.mark.asyncio
async def test_query_routes_preserve_bounded_admin_wire_contract(application) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        drafts = await client.get("/admin/v1/drafts?limit=5&before=cursor-1")
        detail = await client.get("/admin/v1/drafts/draft-1")
        promotions = await client.get("/admin/v1/promotions")
        principals = await client.get("/admin/v1/rbac/principals")
        audit = await client.get(
            "/admin/v1/audit?actorId=owner-1&action=ROLE_GRANTED&targetType=PRINCIPAL"
            "&targetId=author-1"
        )

    assert drafts.status_code == detail.status_code == promotions.status_code == 200
    assert drafts.json() == {
        "items": [
            {
                "draftId": "draft-1",
                "state": "APPROVED",
                "draftVersion": 3,
                "artifactSha256": "a" * 64,
                "questRevision": "quest-r1",
                "closureDigest": "c" * 64,
                "createdBy": "author-1",
                "submittedBy": "author-1",
                "createdAt": "2026-09-05T00:00:00Z",
                "updatedAt": "2026-09-05T00:00:00Z",
                "validatedAt": "2026-09-05T00:00:00Z",
                "submittedAt": "2026-09-05T00:00:00Z",
            }
        ],
        "nextCursor": "next-drafts",
    }
    assert detail.json() == drafts.json()["items"][0]
    assert promotions.json()["items"][0]["promotionId"] == "promotion-1"
    assert principals.json() == {
        "items": [
            {
                "actorId": "owner-1",
                "status": "ACTIVE",
                "createdAt": "2026-09-05T00:00:00Z",
                "updatedAt": "2026-09-05T00:00:00Z",
            }
        ],
        "nextCursor": None,
    }
    assert audit.json()["items"][0] == {
        "auditId": "audit-1",
        "actorId": "owner-1",
        "action": "ROLE_GRANTED",
        "targetType": "PRINCIPAL",
        "targetId": "author-1",
        "requestId": "request-1",
        "idempotencyKey": "key-1",
        "metadata": {"actorId": "author-1", "role": "AUTHOR"},
        "createdAt": "2026-09-05T00:00:00Z",
    }


@pytest.mark.asyncio
async def test_rbac_routes_forward_correlation_and_pin_status_action(application) -> None:
    headers = {"Idempotency-Key": "rbac-1", "X-Request-Id": "request-1"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        granted = await client.post(
            "/admin/v1/rbac/principals/author-1/roles",
            headers=headers,
            json={"role": "AUTHOR", "reason": " onboarding "},
        )
        revoked = await client.request(
            "DELETE",
            "/admin/v1/rbac/principals/author-1/roles/AUTHOR",
            headers=headers | {"Idempotency-Key": "rbac-2"},
            json={"reason": " departed "},
        )
        deactivated = await client.post(
            "/admin/v1/rbac/principals/author-1/deactivate",
            headers=headers | {"Idempotency-Key": "rbac-3"},
            json={"reason": " departed "},
        )

    assert granted.json() == revoked.json() == {"actorId": "author-1", "role": "AUTHOR"}
    assert deactivated.json() == {"actorId": "author-1", "status": "INACTIVE"}
    grant_values = application.state.governance_service.calls[-3][2]
    status_values = application.state.governance_service.calls[-1][2]
    assert grant_values["role"] is AdminRole.AUTHOR
    assert grant_values["request_id"] == "request-1"
    assert grant_values["idempotency_key"] == "rbac-1"
    assert status_values["status"] is PrincipalStatus.INACTIVE


@pytest.mark.asyncio
async def test_governance_routes_reject_unknown_role_and_missing_idempotency(application) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        unknown = await client.post(
            "/admin/v1/rbac/principals/author-1/roles",
            headers={"Idempotency-Key": "rbac-1"},
            json={"role": "SUPERUSER", "reason": "no"},
        )
        missing = await client.post(
            "/admin/v1/rbac/principals/author-1/deactivate",
            json={"reason": "departed"},
        )

    assert unknown.status_code == missing.status_code == 422
    assert unknown.json()["error"]["code"] == "ADMIN_INPUT_INVALID"
    assert missing.json()["error"]["code"] == "ADMIN_INPUT_INVALID"

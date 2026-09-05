from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.domain.admin import DraftRecord, DraftState
from app.services.governance import (
    AdminRole,
    AuditFilters,
    GovernanceService,
    PrincipalStatus,
)
from app.services.promotions import PromotionRecord, PromotionState, VerifyStatus

NOW = datetime(2026, 9, 5, tzinfo=UTC)
OWNER = AdminPrincipal("owner-1", frozenset({"OWNER"}))
AUTHOR = AdminPrincipal("author-1", frozenset({"AUTHOR"}))


def draft(draft_id: str) -> DraftRecord:
    return DraftRecord(
        id=draft_id,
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


def promotion(promotion_id: str) -> PromotionRecord:
    return PromotionRecord(
        id=promotion_id,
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


class FakeRepository:
    def __init__(self) -> None:
        self.drafts = (draft("draft-3"), draft("draft-2"), draft("draft-1"))
        self.promotions = (
            promotion("promotion-3"),
            promotion("promotion-2"),
            promotion("promotion-1"),
        )
        self.calls: list[tuple] = []

    async def get_draft(self, draft_id: str):
        return next((item for item in self.drafts if item.id == draft_id), None)

    async def list_drafts(self, *, limit: int, before: str | None):
        self.calls.append(("list_drafts", limit, before))
        start = 0 if before is None else next(
            index + 1 for index, item in enumerate(self.drafts) if item.id == before
        )
        return self.drafts[start : start + limit]

    async def list_promotions(self, *, limit: int, before: str | None):
        self.calls.append(("list_promotions", limit, before))
        return self.promotions[:limit]

    async def list_principals(self, *, limit: int, before: str | None):
        self.calls.append(("list_principals", limit, before))
        return ()

    async def list_audit(self, filters: AuditFilters, *, limit: int, before: str | None):
        self.calls.append(("list_audit", filters, limit, before))
        return ()

    async def change_role(self, **values):
        self.calls.append(("change_role", values))
        return {"actorId": values["target_actor_id"], "role": values["role"].value}

    async def change_principal_status(self, **values):
        self.calls.append(("change_principal_status", values))
        return {"actorId": values["target_actor_id"], "status": values["status"].value}


@pytest.mark.asyncio
async def test_draft_pages_use_bounded_kind_scoped_opaque_cursors() -> None:
    repository = FakeRepository()
    service = GovernanceService(repository)

    first = await service.list_drafts(AUTHOR, limit=2)
    second = await service.list_drafts(AUTHOR, limit=2, before=first.next_cursor)

    assert [item.id for item in first.items] == ["draft-3", "draft-2"]
    assert first.next_cursor is not None and "draft-2" not in first.next_cursor
    assert [item.id for item in second.items] == ["draft-1"]
    assert second.next_cursor is None
    assert repository.calls == [
        ("list_drafts", 3, None),
        ("list_drafts", 3, "draft-2"),
    ]

    promotion_page = await service.list_promotions(AUTHOR, limit=1)
    with pytest.raises(AdminApiError) as exc_info:
        await service.list_drafts(AUTHOR, before=promotion_page.next_cursor)
    assert exc_info.value.code == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 101, True, "20"])
async def test_query_limits_are_rejected_before_repository(limit: object) -> None:
    repository = FakeRepository()
    service = GovernanceService(repository)

    with pytest.raises(AdminApiError) as exc_info:
        await service.list_drafts(AUTHOR, limit=limit)  # type: ignore[arg-type]

    assert exc_info.value.code == "ADMIN_INPUT_INVALID"
    assert repository.calls == []


@pytest.mark.asyncio
async def test_owner_only_queries_do_not_treat_other_roles_as_hierarchical() -> None:
    repository = FakeRepository()
    service = GovernanceService(repository)

    for operation in (
        lambda: service.list_principals(AUTHOR),
        lambda: service.list_audit(AUTHOR, AuditFilters()),
    ):
        with pytest.raises(AdminApiError) as exc_info:
            await operation()
        assert exc_info.value.code == "ADMIN_FORBIDDEN"

    assert repository.calls == []


@pytest.mark.asyncio
async def test_role_and_status_changes_trim_reason_and_correlation_before_repository() -> None:
    repository = FakeRepository()
    service = GovernanceService(repository)

    role = await service.grant_role(
        OWNER,
        target_actor_id="new-author",
        role=AdminRole.AUTHOR,
        reason="  onboarding  ",
        request_id="request-1",
        idempotency_key="  key-1  ",
    )
    status = await service.change_principal_status(
        OWNER,
        target_actor_id="new-author",
        status=PrincipalStatus.INACTIVE,
        reason="  departed  ",
        request_id="request-2",
        idempotency_key="  key-2  ",
    )

    assert role.actor_id == "new-author" and role.role is AdminRole.AUTHOR
    assert status.actor_id == "new-author" and status.status is PrincipalStatus.INACTIVE
    role_call = repository.calls[0][1]
    status_call = repository.calls[1][1]
    assert role_call["reason"] == "onboarding"
    assert role_call["idempotency_key"] == "key-1"
    assert status_call["reason"] == "departed"
    assert status_call["idempotency_key"] == "key-2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "key"),
    [("", "key"), ("x" * 501, "key"), ("bad\x00reason", "key"), ("ok", "   ")],
)
async def test_invalid_rbac_input_fails_without_persistence(reason: str, key: str) -> None:
    repository = FakeRepository()
    service = GovernanceService(repository)

    with pytest.raises(AdminApiError) as exc_info:
        await service.revoke_role(
            OWNER,
            target_actor_id="author-1",
            role=AdminRole.AUTHOR,
            reason=reason,
            request_id="request-1",
            idempotency_key=key,
        )

    assert exc_info.value.code == "ADMIN_INPUT_INVALID"
    assert repository.calls == []

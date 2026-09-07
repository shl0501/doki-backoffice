from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from promotion_pg_support import (
    CHARACTER_UID as PG_CHARACTER_UID,
)
from promotion_pg_support import (
    HEAD,
    reset_schemas,
    seed_authoring,
    seed_content_head,
    seed_promotion,
)
from promotion_pg_support import (
    NOW as PG_NOW,
)
from promotion_pg_support import (
    PROMOTER as PG_PROMOTER,
)
from promotion_pg_support import (
    PROMOTION_ID as PG_PROMOTION_ID,
)
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.api.routes.authoring import authenticated_principal
from app.api.routes.promotions import get_platform_sync_service
from app.clients.api_svc import ApiSvcClient
from app.config import Settings
from app.db.repository import SqlPlatformSyncRepository
from app.db.schema import (
    audit_events,
    authoring_documents,
    authoring_projects,
    content_drafts,
    environment_promotions,
    idempotency_records,
)
from app.domain.authoring import AdminDependencyUnavailable, AuthoringDocumentInvalid
from app.main import create_app
from app.services.platform_sync import (
    PlatformChapterSyncResult,
    PlatformSyncAttempt,
    PlatformSyncFailed,
    PlatformSyncResult,
    PlatformSyncService,
    PlatformSyncState,
    PlatformSyncTarget,
)
from app.services.promotions import PromotionState
from app.services.reviews import request_fingerprint
from app.services.revisions import CharacterPackInvalid

CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
OTHER_UID = uuid.UUID("22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 9, 5, tzinfo=UTC)
PROMOTER = AdminPrincipal("promoter", frozenset({"PROMOTER"}))


class SyncRepository:
    def __init__(self) -> None:
        self.publication_state = "PUBLISHED"
        self.attempt = PlatformSyncAttempt(
            promotion_id="promotion-1",
            target=PlatformSyncTarget(
                platform_character_id=42,
                character_uid=CHARACTER_UID,
                expected_synced=4,
            ),
            actor_id="promoter",
            idempotency_id="idem-sync-1",
            idempotency_key="sync-1",
            request_id="request-1",
        )
        self.replay: PlatformSyncResult | None = None
        self.completed: list[PlatformChapterSyncResult] = []
        self.failures: list[str] = []

    async def claim_platform_sync(self, **_values):
        return self.replay or self.attempt

    async def complete_platform_sync(self, attempt, response, *, now):
        self.completed.append(response)
        return PlatformSyncResult(
            promotion_id=attempt.promotion_id,
            state=PlatformSyncState.SYNCED,
            character_uid=response.character_uid,
            synced=response.synced,
            error_code=None,
            synced_at=now,
        )

    async def fail_platform_sync(self, attempt, error, *, now):
        self.failures.append(error.code)


class SyncClient:
    def __init__(self, result: PlatformChapterSyncResult | Exception) -> None:
        self.result = result
        self.calls: list[int] = []

    async def sync_character_chapters(self, platform_character_id: int):
        self.calls.append(platform_character_id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.asyncio
async def test_api_svc_client_posts_only_to_chapter_sync_contract() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "characterUid": "11111111-1111-4111-8111-111111111111",
                "synced": 4,
                "syncedAt": "2026-09-05T00:00:00Z",
                "chatReady": True,
                "chapters": [],
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://api.internal") as client:
        result = await ApiSvcClient(
            "https://api.internal",
            "secret",
            client=client,
        ).sync_character_chapters(42)

    assert isinstance(result, PlatformChapterSyncResult)
    assert result.synced == 4
    assert [request.url.path for request in requests] == [
        "/api/v1/admin/characters/42/chapters/sync"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        httpx.Response(400, json={"detail": "bad request"}),
        httpx.Response(503, json={"detail": "unavailable"}),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"characterUid": str(CHARACTER_UID)}),
        httpx.Response(200, json={"characterUid": str(CHARACTER_UID), "synced": False}),
        httpx.ReadTimeout("timed out"),
    ],
)
async def test_api_svc_sync_failures_use_one_safe_retryable_error(outcome) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://api.internal") as client:
        with pytest.raises(PlatformSyncFailed) as raised:
            await ApiSvcClient(
                "https://api.internal",
                "secret",
                client=client,
            ).sync_character_chapters(42)

    assert raised.value.code == "PLATFORM_SYNC_FAILED"
    assert raised.value.retryable is True


@pytest.mark.asyncio
async def test_platform_sync_validates_immutable_uid_and_chapter_count_before_success() -> None:
    repository = SyncRepository()
    client = SyncClient(PlatformChapterSyncResult(CHARACTER_UID, 4))
    service = PlatformSyncService(
        repository,
        client,
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-1",
    )

    result = await service.sync_platform(
        "promotion-1",
        PROMOTER,
        "sync-1",
        request_id="request-1",
    )

    assert result.state is PlatformSyncState.SYNCED
    assert repository.completed == [PlatformChapterSyncResult(CHARACTER_UID, 4)]
    assert client.calls == [42]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        PlatformChapterSyncResult(OTHER_UID, 4),
        PlatformChapterSyncResult(CHARACTER_UID, 3),
    ],
)
async def test_platform_sync_mismatch_is_failed_without_reverting_publication(response) -> None:
    repository = SyncRepository()
    service = PlatformSyncService(
        repository,
        SyncClient(response),
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-1",
    )

    with pytest.raises(PlatformSyncFailed):
        await service.sync_platform("promotion-1", PROMOTER, "sync-1")

    assert repository.failures == ["PLATFORM_SYNC_FAILED"]
    assert repository.publication_state == "PUBLISHED"


@pytest.mark.asyncio
async def test_completed_platform_sync_idempotency_replays_without_api_call() -> None:
    repository = SyncRepository()
    repository.replay = PlatformSyncResult(
        promotion_id="promotion-1",
        state=PlatformSyncState.SYNCED,
        character_uid=CHARACTER_UID,
        synced=4,
        error_code=None,
        synced_at=NOW,
    )
    client = SyncClient(AssertionError("api-svc must not be called for replay"))
    service = PlatformSyncService(repository, client, clock=lambda: NOW)

    result = await service.sync_platform("promotion-1", PROMOTER, "sync-1")

    assert result == repository.replay
    assert client.calls == []


@pytest.mark.asyncio
async def test_platform_sync_requires_publisher_role() -> None:
    service = PlatformSyncService(
        SyncRepository(),
        SyncClient(PlatformChapterSyncResult(CHARACTER_UID, 4)),
        clock=lambda: NOW,
    )

    with pytest.raises(AdminApiError) as raised:
        await service.sync_platform(
            "promotion-1",
            AdminPrincipal("reviewer", frozenset({"REVIEWER"})),
            "sync-1",
        )

    assert raised.value.code == "ADMIN_FORBIDDEN"


@pytest.mark.asyncio
async def test_platform_sync_route_preserves_idempotency_and_audit_headers() -> None:
    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="https://api.internal",
        api_svc_admin_token="secret",
        debug=True,
    )
    app = create_app(settings, check_schema_on_startup=False)

    class RouteService:
        def __init__(self) -> None:
            self.calls = []

        async def sync_platform(
            self,
            promotion_id,
            actor,
            idempotency_key,
            *,
            request_id=None,
        ):
            self.calls.append((promotion_id, actor.actor_id, idempotency_key, request_id))
            return PlatformSyncResult(
                promotion_id=promotion_id,
                state=PlatformSyncState.SYNCED,
                character_uid=CHARACTER_UID,
                synced=4,
                error_code=None,
                synced_at=NOW,
            )

    service = RouteService()
    app.dependency_overrides[authenticated_principal] = lambda: PROMOTER
    app.dependency_overrides[get_platform_sync_service] = lambda: service
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/promotions/promotion-1/platform-sync",
            headers={"Idempotency-Key": "sync-1", "X-Request-Id": "request-1"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "promotionId": "promotion-1",
        "state": "SYNCED",
        "characterUid": str(CHARACTER_UID),
        "synced": 4,
        "errorCode": None,
        "syncedAt": "2026-09-05T00:00:00Z",
    }
    assert service.calls == [("promotion-1", "promoter", "sync-1", "request-1")]


@pytest_asyncio.fixture
async def pg_sync() -> AsyncIterator[SimpleNamespace]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    await reset_schemas(engine)
    await seed_authoring(engine)
    await seed_content_head(engine)
    await seed_promotion(
        engine,
        "a" * 64,
        state=PromotionState.PUBLISHED,
        include_original_claim=False,
        target_release_id=HEAD,
    )
    try:
        yield SimpleNamespace(engine=engine, repository=SqlPlatformSyncRepository(engine))
    finally:
        await engine.dispose()


def _sync_claim_values(
    *,
    key: str = "sync-pg-1",
    promotion_id: str = PG_PROMOTION_ID,
    suffix: str = "1",
) -> dict:
    return {
        "promotion_id": promotion_id,
        "actor": PG_PROMOTER,
        "idempotency_key": key,
        "request_hash": request_fingerprint(
            "SYNC_PLATFORM",
            "promoter",
            promotion_id,
            {"promotionId": promotion_id},
        ),
        "idempotency_id": f"idem-sync-pg-{suffix}",
        "audit_id": f"audit-sync-pg-{suffix}",
        "request_id": f"request-sync-pg-{suffix}",
        "now": PG_NOW,
    }


async def _assert_durable_failed_sync(pg_sync, key: str, request_id: str) -> None:
    async with pg_sync.engine.connect() as connection:
        promotion = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
        idempotency = (
            (
                await connection.execute(
                    sa.select(idempotency_records).where(
                        idempotency_records.c.operation == "SYNC_PLATFORM",
                        idempotency_records.c.idempotency_key == key,
                    )
                )
            )
            .mappings()
            .one()
        )
        audits = (
            await connection.execute(
                sa.select(
                    audit_events.c.action,
                    audit_events.c.request_id,
                    audit_events.c.idempotency_key,
                )
                .where(audit_events.c.idempotency_key == key)
                .order_by(audit_events.c.created_at, audit_events.c.id)
            )
        ).all()
    assert promotion["state"] == "PUBLISHED"
    assert promotion["platform_sync_state"] == "FAILED"
    assert promotion["platform_sync_error_code"] == "PLATFORM_SYNC_FAILED"
    assert idempotency["state"] == "COMPLETED"
    assert idempotency["status_code"] == 503
    assert idempotency["response_body"] == {
        "error": {
            "code": "PLATFORM_SYNC_FAILED",
            "message": "플랫폼 동기화에 실패했습니다.",
            "retryable": True,
            "details": {},
            "statusCode": 503,
        }
    }
    assert len(audits) == 2
    assert set(audits) == {
        ("PLATFORM_SYNC_PENDING", request_id, key),
        ("PLATFORM_SYNC_FAILED", request_id, key),
    }


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_claim_uses_pinned_revision_identity_after_draft_change(
    pg_sync,
) -> None:
    async with pg_sync.engine.begin() as connection:
        await connection.execute(
            sa.update(content_drafts)
            .where(content_drafts.c.id == "draft-pg-1")
            .values(state="REJECTED", draft_version=2)
        )

    attempt = await pg_sync.repository.claim_platform_sync(**_sync_claim_values())

    assert isinstance(attempt, PlatformSyncAttempt)
    assert attempt.target == PlatformSyncTarget(42, PG_CHARACTER_UID, 4)
    async with pg_sync.engine.connect() as connection:
        row = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
    assert row["state"] == "PUBLISHED"
    assert row["platform_sync_state"] == "PENDING"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_rejects_project_identity_that_disagrees_with_immutable_ledger(
    pg_sync,
) -> None:
    async with pg_sync.engine.begin() as connection:
        await connection.execute(
            sa.update(authoring_projects)
            .where(authoring_projects.c.id == "project-pg-1")
            .values(platform_character_id=77)
        )

    with pytest.raises(PlatformSyncFailed):
        await pg_sync.repository.claim_platform_sync(**_sync_claim_values())


@pytest.mark.pg
@pytest.mark.asyncio
async def test_invalid_pinned_target_durably_fails_and_replays_before_external_call(
    pg_sync,
) -> None:
    async with pg_sync.engine.begin() as connection:
        original = (
            (
                await connection.execute(
                    sa.select(authoring_documents).where(
                        authoring_documents.c.project_id == "project-pg-1",
                        authoring_documents.c.document_type == "PLATFORM_LEDGER",
                        authoring_documents.c.document_key == "authoritative",
                    )
                )
            )
            .mappings()
            .one()
        )
        await connection.execute(
            sa.update(authoring_documents)
            .where(
                authoring_documents.c.project_id == "project-pg-1",
                authoring_documents.c.document_type == "PLATFORM_LEDGER",
                authoring_documents.c.document_key == "authoritative",
            )
            .values(body={"malformed": True}, body_sha256="f" * 64)
        )

    sequence = iter(range(10))
    client = SyncClient(PlatformChapterSyncResult(PG_CHARACTER_UID, 4))
    service = PlatformSyncService(
        pg_sync.repository,
        client,
        clock=lambda: PG_NOW,
        id_factory=lambda prefix: f"{prefix}-invalid-{next(sequence)}",
    )

    for _ in range(2):
        with pytest.raises(AdminApiError) as raised:
            await service.sync_platform(
                PG_PROMOTION_ID,
                PG_PROMOTER,
                "sync-invalid-1",
                request_id="request-invalid-1",
            )
        assert raised.value.code == "PLATFORM_SYNC_FAILED"

    assert client.calls == []
    async with pg_sync.engine.connect() as connection:
        promotion = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
        idempotency = (
            (
                await connection.execute(
                    sa.select(idempotency_records).where(
                        idempotency_records.c.operation == "SYNC_PLATFORM",
                        idempotency_records.c.idempotency_key == "sync-invalid-1",
                    )
                )
            )
            .mappings()
            .one()
        )
        audits = (
            await connection.execute(
                sa.select(
                    audit_events.c.action,
                    audit_events.c.request_id,
                    audit_events.c.idempotency_key,
                ).order_by(audit_events.c.created_at, audit_events.c.id)
            )
        ).all()
    assert promotion["state"] == "PUBLISHED"
    assert promotion["platform_sync_state"] == "FAILED"
    assert promotion["platform_sync_error_code"] == "PLATFORM_SYNC_FAILED"
    assert idempotency["state"] == "COMPLETED"
    assert idempotency["status_code"] == 503
    assert idempotency["response_body"]["error"]["code"] == "PLATFORM_SYNC_FAILED"
    assert len(audits) == 2
    assert set(audits) == {
        ("PLATFORM_SYNC_PENDING", "request-invalid-1", "sync-invalid-1"),
        ("PLATFORM_SYNC_FAILED", "request-invalid-1", "sync-invalid-1"),
    }

    async with pg_sync.engine.begin() as connection:
        await connection.execute(
            sa.update(authoring_documents)
            .where(
                authoring_documents.c.project_id == "project-pg-1",
                authoring_documents.c.document_type == "PLATFORM_LEDGER",
                authoring_documents.c.document_key == "authoritative",
            )
            .values(body=original["body"], body_sha256=original["body_sha256"])
        )

    retried = await service.sync_platform(
        PG_PROMOTION_ID,
        PG_PROMOTER,
        "sync-invalid-2",
        request_id="request-invalid-2",
    )

    assert retried.state is PlatformSyncState.SYNCED
    assert client.calls == [42]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_character_pack_error_after_claim_is_failed_and_same_key_replays_without_prepare(
    pg_sync,
) -> None:
    original_reconstruct = pg_sync.repository._authoring._revision_from_row
    reconstruction_calls = 0

    async def invalid_pack(_connection, _row):
        nonlocal reconstruction_calls
        reconstruction_calls += 1
        raise CharacterPackInvalid("QUEST")

    pg_sync.repository._authoring._revision_from_row = invalid_pack
    sequence = iter(range(10))
    client = SyncClient(PlatformChapterSyncResult(PG_CHARACTER_UID, 4))
    service = PlatformSyncService(
        pg_sync.repository,
        client,
        clock=lambda: PG_NOW,
        id_factory=lambda prefix: f"{prefix}-pack-{next(sequence)}",
    )

    for _ in range(2):
        with pytest.raises(AdminApiError) as raised:
            await service.sync_platform(
                PG_PROMOTION_ID,
                PG_PROMOTER,
                "sync-pack-1",
                request_id="request-pack-1",
            )
        assert raised.value.code == "PLATFORM_SYNC_FAILED"

    assert reconstruction_calls == 1
    assert client.calls == []
    await _assert_durable_failed_sync(pg_sync, "sync-pack-1", "request-pack-1")

    pg_sync.repository._authoring._revision_from_row = original_reconstruct
    retried = await service.sync_platform(
        PG_PROMOTION_ID,
        PG_PROMOTER,
        "sync-pack-2",
        request_id="request-pack-2",
    )

    assert retried.state is PlatformSyncState.SYNCED
    assert client.calls == [42]


@pytest.mark.pg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preparation_error",
    [
        pytest.param(
            AuthoringDocumentInvalid("QUEST", "documentKey"),
            id="validation-admin-error",
        ),
        pytest.param(AdminDependencyUnavailable(), id="dependency-error"),
        pytest.param(
            sa.exc.OperationalError("SELECT pinned revision", {}, RuntimeError("reset")),
            id="sqlalchemy-error",
        ),
        pytest.param(RuntimeError("internal secret"), id="programming-error"),
    ],
)
async def test_any_ordinary_preparation_error_after_claim_is_safely_failed_then_retryable(
    pg_sync,
    preparation_error: Exception,
) -> None:
    original_prepare = pg_sync.repository.prepare_platform_sync
    preparation_calls = 0

    async def fail_once(claim):
        nonlocal preparation_calls
        preparation_calls += 1
        if preparation_calls == 1:
            raise preparation_error
        return await original_prepare(claim)

    pg_sync.repository.prepare_platform_sync = fail_once
    sequence = iter(range(10))
    client = SyncClient(PlatformChapterSyncResult(PG_CHARACTER_UID, 4))
    service = PlatformSyncService(
        pg_sync.repository,
        client,
        clock=lambda: PG_NOW,
        id_factory=lambda prefix: f"{prefix}-prepare-{next(sequence)}",
    )

    with pytest.raises(AdminApiError) as raised:
        await service.sync_platform(
            PG_PROMOTION_ID,
            PG_PROMOTER,
            "sync-prepare-1",
            request_id="request-prepare-1",
        )

    assert raised.value.code == "PLATFORM_SYNC_FAILED"
    assert raised.value.details == {}
    assert client.calls == []
    await _assert_durable_failed_sync(pg_sync, "sync-prepare-1", "request-prepare-1")

    retried = await service.sync_platform(
        PG_PROMOTION_ID,
        PG_PROMOTER,
        "sync-prepare-2",
        request_id="request-prepare-2",
    )

    assert retried.state is PlatformSyncState.SYNCED
    assert preparation_calls == 2
    assert client.calls == [42]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_post_claim_cancellation_is_not_normalized_or_finalized(pg_sync) -> None:
    async def cancel_prepare(_claim):
        raise asyncio.CancelledError

    pg_sync.repository.prepare_platform_sync = cancel_prepare
    client = SyncClient(PlatformChapterSyncResult(PG_CHARACTER_UID, 4))
    service = PlatformSyncService(
        pg_sync.repository,
        client,
        clock=lambda: PG_NOW,
        id_factory=lambda prefix: f"{prefix}-cancel",
    )

    with pytest.raises(asyncio.CancelledError):
        await service.sync_platform(
            PG_PROMOTION_ID,
            PG_PROMOTER,
            "sync-cancel-1",
            request_id="request-cancel-1",
        )

    assert client.calls == []
    async with pg_sync.engine.connect() as connection:
        promotion = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
        idempotency = (
            (
                await connection.execute(
                    sa.select(idempotency_records).where(
                        idempotency_records.c.idempotency_key == "sync-cancel-1"
                    )
                )
            )
            .mappings()
            .one()
        )
        actions = (
            (
                await connection.execute(
                    sa.select(audit_events.c.action).where(
                        audit_events.c.idempotency_key == "sync-cancel-1"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert promotion["platform_sync_state"] == "PENDING"
    assert idempotency["state"] == "IN_PROGRESS"
    assert actions == ["PLATFORM_SYNC_PENDING"]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_unavailable_failure_finalizer_surfaces_safe_dependency_error(pg_sync) -> None:
    finalizer_calls = 0

    async def fail_prepare(_claim):
        raise RuntimeError("preparation detail must not escape")

    async def unavailable_finalizer(_claim, error, *, now):
        nonlocal finalizer_calls
        finalizer_calls += 1
        assert error.code == "PLATFORM_SYNC_FAILED"
        assert now == PG_NOW
        raise AdminDependencyUnavailable()

    pg_sync.repository.prepare_platform_sync = fail_prepare
    pg_sync.repository.fail_platform_sync = unavailable_finalizer
    client = SyncClient(PlatformChapterSyncResult(PG_CHARACTER_UID, 4))
    service = PlatformSyncService(
        pg_sync.repository,
        client,
        clock=lambda: PG_NOW,
        id_factory=lambda prefix: f"{prefix}-finalizer-down",
    )

    with pytest.raises(AdminApiError) as raised:
        await service.sync_platform(
            PG_PROMOTION_ID,
            PG_PROMOTER,
            "sync-finalizer-down-1",
            request_id="request-finalizer-down-1",
        )

    assert raised.value.code == "ADMIN_DEPENDENCY_UNAVAILABLE"
    assert finalizer_calls == 1
    assert client.calls == []


@pytest.mark.pg
@pytest.mark.asyncio
async def test_concurrent_sql_platform_sync_claims_have_exactly_one_winner(pg_sync) -> None:
    outcomes = await asyncio.gather(
        pg_sync.repository.claim_platform_sync(**_sync_claim_values(suffix="first")),
        pg_sync.repository.claim_platform_sync(
            **_sync_claim_values(key="sync-pg-2", suffix="second")
        ),
        return_exceptions=True,
    )

    assert sum(isinstance(outcome, PlatformSyncAttempt) for outcome in outcomes) == 1
    errors = [outcome for outcome in outcomes if isinstance(outcome, AdminApiError)]
    assert [error.code for error in errors] == ["IDEMPOTENCY_IN_PROGRESS"]
    async with pg_sync.engine.connect() as connection:
        assert (
            await connection.execute(
                sa.select(sa.func.count())
                .select_from(idempotency_records)
                .where(idempotency_records.c.operation == "SYNC_PLATFORM")
            )
        ).scalar_one() == 1


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_rejects_same_key_for_a_different_promotion(pg_sync) -> None:
    await seed_promotion(
        pg_sync.engine,
        "a" * 64,
        state=PromotionState.PUBLISHED,
        promotion_id="promotion-pg-2",
        include_original_claim=False,
        target_release_id=HEAD,
    )
    first = await pg_sync.repository.claim_platform_sync(**_sync_claim_values())
    assert isinstance(first, PlatformSyncAttempt)

    with pytest.raises(AdminApiError) as reused:
        await pg_sync.repository.claim_platform_sync(
            **_sync_claim_values(promotion_id="promotion-pg-2", suffix="2")
        )

    assert reused.value.code == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_success_completes_and_replays_atomically(pg_sync) -> None:
    values = _sync_claim_values()
    attempt = await pg_sync.repository.claim_platform_sync(**values)
    assert isinstance(attempt, PlatformSyncAttempt)
    response = PlatformChapterSyncResult(PG_CHARACTER_UID, 4)

    completed = await pg_sync.repository.complete_platform_sync(
        attempt,
        response,
        now=PG_NOW,
    )
    replay = await pg_sync.repository.claim_platform_sync(
        **(values | {"idempotency_id": "idem-unused", "audit_id": "audit-unused"})
    )

    assert replay == completed
    assert completed.state is PlatformSyncState.SYNCED
    async with pg_sync.engine.connect() as connection:
        promotion = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
        actions = (
            await connection.execute(
                sa.select(
                    audit_events.c.action,
                    audit_events.c.request_id,
                    audit_events.c.idempotency_key,
                ).order_by(audit_events.c.created_at, audit_events.c.id)
            )
        ).all()
    assert promotion["state"] == "PUBLISHED"
    assert promotion["platform_sync_state"] == "SYNCED"
    assert promotion["platform_synced_at"] == PG_NOW
    assert len(actions) == 2
    assert set(actions) == {
        ("PLATFORM_SYNC_PENDING", "request-sync-pg-1", "sync-pg-1"),
        ("PLATFORM_SYNCED", "request-sync-pg-1", "sync-pg-1"),
    }


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_failure_is_retryable_and_preserves_content_head(pg_sync) -> None:
    first = await pg_sync.repository.claim_platform_sync(**_sync_claim_values())
    assert isinstance(first, PlatformSyncAttempt)
    failure = PlatformSyncFailed()
    await pg_sync.repository.fail_platform_sync(first, failure, now=PG_NOW)

    with pytest.raises(AdminApiError) as replayed:
        await pg_sync.repository.claim_platform_sync(**_sync_claim_values())
    assert replayed.value.code == "PLATFORM_SYNC_FAILED"

    retry = await pg_sync.repository.claim_platform_sync(
        **_sync_claim_values(key="sync-pg-2", suffix="2")
    )
    assert isinstance(retry, PlatformSyncAttempt)
    completed = await pg_sync.repository.complete_platform_sync(
        retry,
        PlatformChapterSyncResult(PG_CHARACTER_UID, 4),
        now=PG_NOW,
    )

    assert completed.state is PlatformSyncState.SYNCED
    async with pg_sync.engine.connect() as connection:
        promotion = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == PG_PROMOTION_ID
                    )
                )
            )
            .mappings()
            .one()
        )
        head = await connection.scalar(
            sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
        )
    assert promotion["state"] == "PUBLISHED"
    assert head == HEAD


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_platform_sync_rejects_non_published_promotion(pg_sync) -> None:
    async with pg_sync.engine.begin() as connection:
        await connection.execute(
            sa.update(environment_promotions)
            .where(environment_promotions.c.id == PG_PROMOTION_ID)
            .values(state="FAILED", error_code="CONTENT_VERIFY_FAILED")
        )

    with pytest.raises(AdminApiError) as raised:
        await pg_sync.repository.claim_platform_sync(**_sync_claim_values())

    assert raised.value.code == "PROMOTION_INTENT_CONFLICT"

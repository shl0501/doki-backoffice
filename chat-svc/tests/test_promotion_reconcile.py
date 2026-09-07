from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from promotion_pg_support import (
    PROMOTER as PG_PROMOTER,
)
from promotion_pg_support import (
    PROMOTION_ID as PG_PROMOTION_ID,
)
from promotion_pg_support import (
    SECOND_PROMOTER,
    reset_schemas,
    seed_authoring,
    seed_content_head,
    seed_promotion,
)
from promotion_pg_support import (
    promotion_command as pg_promotion_command,
)
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.api.routes.authoring import authenticated_principal
from app.api.routes.promotions import get_promotion_service
from app.config import Settings
from app.db.promotion_repository import SqlPromotionRepository
from app.db.publisher import OverlayPublisher, PublicationResult, VerificationResult
from app.db.schema import (
    audit_events,
    content_drafts,
    content_release_head,
    content_releases,
    environment_promotions,
    idempotency_records,
    role_bindings,
)
from app.main import create_app
from app.services.promotions import (
    PromotionAttempt,
    PromotionCommand,
    PromotionRecord,
    PromotionService,
    PromotionState,
    VerifyStatus,
)

HEAD = "release-11111111111111111111111111111111"
TARGET = "release-22222222222222222222222222222222"
MANIFEST = "a" * 64
NOW = datetime(2026, 9, 5, tzinfo=UTC)
PROMOTER = AdminPrincipal("promoter", frozenset({"PROMOTER"}))
RECONCILER = AdminPrincipal("reconciler", frozenset({"PROMOTER"}))


def _pending() -> PromotionRecord:
    return PromotionRecord(
        id="promotion-1",
        draft_id="draft-1",
        draft_version=1,
        environment="staging",
        state=PromotionState.PENDING,
        actor_id="promoter",
        review_id="review-1",
        authoring_revision_id="revision-1",
        planned_manifest_hash=MANIFEST,
        artifact_sha256="b" * 64,
        closure_digest="c" * 64,
        expected_release_id=HEAD,
        source_environment=None,
        source_release_id=None,
        target_release_id=None,
        verify_status=None,
        error_code=None,
        created_at=NOW,
        completed_at=None,
    )


class RecoveryRepository:
    def __init__(self, record: PromotionRecord | None = None) -> None:
        self.record = record or _pending()
        self.attempt = PromotionAttempt(
            self.record,
            SimpleNamespace(id="revision-1"),
            "idem-1",
        )
        self.failures: list[str] = []

    async def prepare_reconciliation(self, promotion_id, actor):
        assert promotion_id == self.record.id
        assert actor == PROMOTER
        return self.record if self.record.state is not PromotionState.PENDING else self.attempt

    async def finalize_promotion(self, attempt, publication, verification, *, now):
        self.record = replace(
            attempt.promotion,
            state=PromotionState.PUBLISHED,
            target_release_id=publication.release_id,
            verify_status=VerifyStatus.PASSED,
            completed_at=now,
        )
        return self.record

    async def fail_promotion(self, attempt, error, *, now):
        self.failures.append(error.code)
        self.record = replace(
            attempt.promotion,
            state=(
                PromotionState.CONFLICT
                if error.code
                in {"CONTENT_RELEASE_HEAD_CONFLICT", "CONTENT_IMMUTABLE_VERSION_CONFLICT"}
                else PromotionState.FAILED
            ),
            verify_status=(VerifyStatus.FAILED if error.code == "CONTENT_VERIFY_FAILED" else None),
            error_code=error.code,
            completed_at=now,
        )
        return self.record


class RecoveryPublisher:
    def __init__(
        self,
        *,
        head: str = TARGET,
        successors: tuple[PublicationResult, ...] = (PublicationResult(TARGET, MANIFEST),),
        verification: VerificationResult | None = None,
    ) -> None:
        self.head = head
        self.successors = successors
        self.verification = verification or VerificationResult(
            TARGET,
            MANIFEST,
            MANIFEST,
            MANIFEST,
            True,
            (),
        )
        self.published: list[tuple[object, str, str, str]] = []
        self.verified: list[tuple[str, str]] = []

    async def recovery_snapshot(self, expected_release_id):
        assert expected_release_id == HEAD
        return SimpleNamespace(
            current_release_id=self.head,
            successors=self.successors,
        )

    async def verify(self, release_id, expected_manifest_hash):
        self.verified.append((release_id, expected_manifest_hash))
        return replace(
            self.verification,
            release_id=release_id,
            expected_manifest_hash=expected_manifest_hash,
        )

    async def publish(
        self,
        revision,
        expected_release_id,
        actor_id,
        *,
        planned_manifest_hash,
    ):
        self.published.append((revision, expected_release_id, actor_id, planned_manifest_hash))
        return PublicationResult(TARGET, MANIFEST)


class NoContentPublisher:
    def __init__(self) -> None:
        self.accessed = False

    async def recovery_snapshot(self, _expected_release_id):
        self.accessed = True
        raise AssertionError("a mismatched environment must not inspect Content")


@pytest.mark.parametrize(
    ("crash_point", "head", "successors", "expected_publish_count"),
    [
        ("AFTER_PENDING", HEAD, (), 1),
        ("AFTER_CONTENT_COMMIT", TARGET, (PublicationResult(TARGET, MANIFEST),), 0),
        ("BEFORE_TERMINALIZE", TARGET, (PublicationResult(TARGET, MANIFEST),), 0),
    ],
)
@pytest.mark.asyncio
async def test_reconcile_recovers_each_crash_boundary(
    crash_point: str,
    head: str,
    successors: tuple[PublicationResult, ...],
    expected_publish_count: int,
) -> None:
    repository = RecoveryRepository()
    publisher = RecoveryPublisher(head=head, successors=successors)
    service = PromotionService(
        repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
    )

    recovered = await service.reconcile("promotion-1", PROMOTER)

    assert recovered.state is PromotionState.PUBLISHED
    assert recovered.target_release_id == TARGET
    assert len(publisher.published) == expected_publish_count, crash_point
    if publisher.published:
        assert publisher.published[0][3] == MANIFEST


@pytest.mark.asyncio
async def test_reconcile_preserves_initiator_and_records_actual_terminal_executor():
    class ExecutorRepository(RecoveryRepository):
        terminal_attempt: PromotionAttempt | None = None

        async def prepare_reconciliation(self, promotion_id, actor):
            assert promotion_id == self.record.id
            return replace(self.attempt, executor_actor_id=actor.actor_id)

        async def finalize_promotion(self, attempt, publication, verification, *, now):
            self.terminal_attempt = attempt
            return await super().finalize_promotion(attempt, publication, verification, now=now)

    repository = ExecutorRepository()
    service = PromotionService(
        repository,
        RecoveryPublisher(),
        content_environment="staging",
        clock=lambda: NOW,
    )

    recovered = await service.reconcile("promotion-1", RECONCILER)

    assert recovered.actor_id == "promoter"
    assert repository.terminal_attempt is not None
    assert repository.terminal_attempt.executor_actor_id == "reconciler"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("head", "successors", "error_code"),
    [
        (
            TARGET,
            (PublicationResult(TARGET, "f" * 64),),
            "CONTENT_IMMUTABLE_VERSION_CONFLICT",
        ),
        (
            "release-33333333333333333333333333333333",
            (
                PublicationResult(TARGET, MANIFEST),
                PublicationResult("release-33333333333333333333333333333333", MANIFEST),
            ),
            "CONTENT_RELEASE_HEAD_CONFLICT",
        ),
        (
            "release-33333333333333333333333333333333",
            (),
            "CONTENT_RELEASE_HEAD_CONFLICT",
        ),
    ],
)
async def test_reconcile_terminalizes_ambiguous_or_conflicting_content(
    head: str,
    successors: tuple[PublicationResult, ...],
    error_code: str,
) -> None:
    repository = RecoveryRepository()
    publisher = RecoveryPublisher(head=head, successors=successors)
    service = PromotionService(
        repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
    )

    recovered = await service.reconcile("promotion-1", PROMOTER)

    assert recovered.state is PromotionState.CONFLICT
    assert recovered.error_code == error_code
    assert publisher.verified == []
    assert publisher.published == []


@pytest.mark.asyncio
async def test_repeat_reconciliation_returns_terminal_record_without_content_access() -> None:
    terminal_record = replace(
        _pending(),
        state=PromotionState.PUBLISHED,
        target_release_id=TARGET,
        verify_status=VerifyStatus.PASSED,
        completed_at=NOW,
    )
    repository = RecoveryRepository(terminal_record)

    async def return_terminal(_promotion_id, _actor):
        return terminal_record

    repository.prepare_reconciliation = return_terminal

    class NeverPublisher:
        async def recovery_snapshot(self, _expected_release_id):
            raise AssertionError("terminal reconciliation must not inspect Content")

    service = PromotionService(
        repository,
        NeverPublisher(),
        content_environment="staging",
        clock=lambda: NOW,
    )

    assert await service.reconcile("promotion-1", PROMOTER) == terminal_record


@pytest.mark.parametrize("state", [PromotionState.PENDING, PromotionState.PUBLISHED])
@pytest.mark.asyncio
async def test_reconcile_rejects_cross_environment_before_content_or_terminal_mutation(
    state: PromotionState,
) -> None:
    record = replace(
        _pending(),
        environment="production",
        state=state,
        target_release_id=TARGET if state is PromotionState.PUBLISHED else None,
        verify_status=VerifyStatus.PASSED if state is PromotionState.PUBLISHED else None,
        completed_at=NOW if state is PromotionState.PUBLISHED else None,
    )
    repository = RecoveryRepository(record)
    publisher = NoContentPublisher()
    service = PromotionService(
        repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
    )

    with pytest.raises(AdminApiError) as raised:
        await service.reconcile(record.id, PROMOTER)

    assert raised.value.code == "PROMOTION_INTENT_CONFLICT"
    assert publisher.accessed is False
    assert repository.failures == []


@pytest.mark.asyncio
async def test_terminal_promotion_replay_precedes_mutable_role_and_draft_preflight() -> None:
    terminal_record = replace(
        _pending(),
        state=PromotionState.PUBLISHED,
        target_release_id=TARGET,
        verify_status=VerifyStatus.PASSED,
        completed_at=NOW,
    )

    class ReplayRepository:
        async def replay_promotion(self, **_values):
            return terminal_record

        async def resolve_promotion(self, **_values):
            raise AssertionError("terminal replay must precede draft preflight")

    class NeverPublisher:
        async def plan(self, _revision, _expected_release_id):
            raise AssertionError("terminal replay must not inspect Content")

    service = PromotionService(
        ReplayRepository(),
        NeverPublisher(),
        content_environment="staging",
        clock=lambda: NOW,
    )
    actor_without_mutation_roles = AdminPrincipal("promoter", frozenset())

    replay = await service.promote(
        PromotionCommand(
            environment="staging",
            draft_id="draft-1",
            draft_version=1,
            expected_release_id=HEAD,
        ),
        actor_without_mutation_roles,
        "publish-1",
    )

    assert replay == terminal_record


@pytest_asyncio.fixture
async def pg_recovery() -> AsyncIterator[SimpleNamespace]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    admin_engine = create_async_engine(database_url)
    content_engine = create_async_engine(database_url)
    await reset_schemas(admin_engine)
    revision = await seed_authoring(admin_engine)
    await seed_content_head(content_engine)
    publisher = OverlayPublisher(content_engine)
    plan = await publisher.plan(revision, HEAD)
    await seed_promotion(admin_engine, plan.manifest_hash)
    repository = SqlPromotionRepository(admin_engine)
    service = PromotionService(
        repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
    )
    try:
        yield SimpleNamespace(
            admin_engine=admin_engine,
            content_engine=content_engine,
            revision=revision,
            plan=plan,
            repository=repository,
            publisher=publisher,
            service=service,
        )
    finally:
        await admin_engine.dispose()
        await content_engine.dispose()


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_reconciliation_loads_only_the_pinned_revision_after_draft_changes(
    pg_recovery,
) -> None:
    async with pg_recovery.admin_engine.begin() as connection:
        await connection.execute(
            sa.update(content_drafts)
            .where(content_drafts.c.id == "draft-pg-1")
            .values(state="REJECTED", draft_version=2)
        )

    prepared = await pg_recovery.repository.prepare_reconciliation(
        PG_PROMOTION_ID,
        PG_PROMOTER,
    )

    assert isinstance(prepared, PromotionAttempt)
    assert prepared.revision.id == "revision-pg-1"
    assert prepared.promotion.authoring_revision_id == prepared.revision.id


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_reconciliation_preserves_not_found_contract(pg_recovery) -> None:
    with pytest.raises(AdminApiError) as raised:
        await pg_recovery.repository.prepare_reconciliation("promotion-missing", PG_PROMOTER)

    assert raised.value.code == "PROMOTION_NOT_FOUND"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_reconcile_route_rejects_wrong_pool_before_content_with_real_repository(
    pg_recovery,
) -> None:
    async with pg_recovery.admin_engine.begin() as connection:
        await connection.execute(
            sa.update(environment_promotions)
            .where(environment_promotions.c.id == PG_PROMOTION_ID)
            .values(environment="production")
        )
        await connection.execute(
            sa.update(role_bindings)
            .where(role_bindings.c.id == "role-promoter")
            .values(role="PRODUCTION_PUBLISHER")
        )

    publisher = NoContentPublisher()
    service = PromotionService(
        pg_recovery.repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
    )
    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="https://api.internal",
        api_svc_admin_token="secret",
        debug=True,
    )
    app = create_app(settings, check_schema_on_startup=False)
    actor = AdminPrincipal("promoter", frozenset({"PRODUCTION_PUBLISHER"}))
    app.dependency_overrides[authenticated_principal] = lambda: actor
    app.dependency_overrides[get_promotion_service] = lambda: service
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(f"/admin/v1/promotions/{PG_PROMOTION_ID}/reconcile")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROMOTION_INTENT_CONFLICT"
    assert publisher.accessed is False
    async with pg_recovery.admin_engine.connect() as connection:
        state = await connection.scalar(
            sa.select(environment_promotions.c.state).where(
                environment_promotions.c.id == PG_PROMOTION_ID
            )
        )
    assert state == "PENDING"


@pytest.mark.pg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "crash_point",
    ["AFTER_PENDING", "AFTER_CONTENT_COMMIT", "BEFORE_TERMINALIZE"],
)
async def test_postgresql_reconcile_recovers_all_transaction_boundaries(
    pg_recovery,
    crash_point: str,
) -> None:
    if crash_point != "AFTER_PENDING":
        publication = await pg_recovery.publisher.publish(
            pg_recovery.revision,
            HEAD,
            "promoter",
            planned_manifest_hash=pg_recovery.plan.manifest_hash,
        )
        if crash_point == "BEFORE_TERMINALIZE":
            verification = await pg_recovery.publisher.verify(
                publication.release_id,
                pg_recovery.plan.manifest_hash,
            )
            assert verification.passed
    async with pg_recovery.admin_engine.begin() as connection:
        await connection.execute(
            sa.update(content_drafts)
            .where(content_drafts.c.id == "draft-pg-1")
            .values(state="REJECTED")
        )

    recovered = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)
    repeated = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)

    assert recovered.state is PromotionState.PUBLISHED
    assert repeated == recovered
    assert recovered.target_release_id == await pg_recovery.publisher.current_head()
    async with pg_recovery.admin_engine.connect() as connection:
        stored = (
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
                        idempotency_records.c.id == "idem-promotion-pg-1"
                    )
                )
            )
            .mappings()
            .one()
        )
    assert stored["state"] == "PUBLISHED"
    assert idempotency["state"] == "COMPLETED"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_postgresql_reconcile_terminal_audit_attributes_actual_executor(
    pg_recovery,
) -> None:
    recovered = await pg_recovery.service.reconcile(PG_PROMOTION_ID, SECOND_PROMOTER)

    assert recovered.state is PromotionState.PUBLISHED
    async with pg_recovery.admin_engine.connect() as connection:
        terminal = (
            (
                await connection.execute(
                    sa.select(audit_events).where(audit_events.c.action == "PROMOTION_PUBLISHED")
                )
            )
            .mappings()
            .one()
        )
    assert terminal["actor_id"] == SECOND_PROMOTER.actor_id
    assert terminal["metadata"]["initiatorActorId"] == PG_PROMOTER.actor_id


@pytest.mark.pg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("successor_count", "matching_manifest", "expected_state", "expected_code"),
    [
        (1, False, PromotionState.CONFLICT, "CONTENT_IMMUTABLE_VERSION_CONFLICT"),
        (2, True, PromotionState.CONFLICT, "CONTENT_RELEASE_HEAD_CONFLICT"),
    ],
)
async def test_postgresql_reconcile_refuses_mismatched_or_ambiguous_successors(
    pg_recovery,
    successor_count: int,
    matching_manifest: bool,
    expected_state: PromotionState,
    expected_code: str,
) -> None:
    release_ids = [
        "release-22222222222222222222222222222222",
        "release-33333333333333333333333333333333",
    ][:successor_count]
    async with pg_recovery.content_engine.begin() as connection:
        for release_id in release_ids:
            await connection.execute(
                sa.insert(content_releases).values(
                    id=release_id,
                    previous_release_id=HEAD,
                    manifest_hash=(
                        pg_recovery.plan.manifest_hash if matching_manifest else "f" * 64
                    ),
                    published_by="external-writer",
                )
            )
        await connection.execute(
            sa.update(content_release_head)
            .where(content_release_head.c.singleton == 1)
            .values(release_id=release_ids[0])
        )

    recovered = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)

    assert recovered.state is expected_state
    assert recovered.error_code == expected_code
    assert await pg_recovery.publisher.current_head() == release_ids[0]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_postgresql_reconcile_refuses_advanced_head_without_direct_successor(
    pg_recovery,
) -> None:
    advanced = "release-44444444444444444444444444444444"
    async with pg_recovery.content_engine.begin() as connection:
        await connection.execute(
            sa.insert(content_releases).values(
                id=advanced,
                previous_release_id=None,
                manifest_hash="f" * 64,
                published_by="external-writer",
            )
        )
        await connection.execute(
            sa.update(content_release_head)
            .where(content_release_head.c.singleton == 1)
            .values(release_id=advanced)
        )

    recovered = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)

    assert recovered.state is PromotionState.CONFLICT
    assert recovered.error_code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert await pg_recovery.publisher.current_head() == advanced


@pytest.mark.pg
@pytest.mark.asyncio
async def test_postgresql_reconcile_requires_successful_read_only_verification(
    pg_recovery,
) -> None:
    incomplete = "release-55555555555555555555555555555555"
    async with pg_recovery.content_engine.begin() as connection:
        await connection.execute(
            sa.insert(content_releases).values(
                id=incomplete,
                previous_release_id=HEAD,
                manifest_hash=pg_recovery.plan.manifest_hash,
                published_by="interrupted-writer",
            )
        )
        await connection.execute(
            sa.update(content_release_head)
            .where(content_release_head.c.singleton == 1)
            .values(release_id=incomplete)
        )

    recovered = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)

    assert recovered.state is PromotionState.FAILED
    assert recovered.verify_status is VerifyStatus.FAILED
    assert recovered.error_code == "CONTENT_VERIFY_FAILED"
    assert await pg_recovery.publisher.current_head() == incomplete


@pytest.mark.pg
@pytest.mark.asyncio
async def test_concurrent_postgresql_reconcilers_converge_on_one_successor(
    pg_recovery,
) -> None:
    first, second = await asyncio.gather(
        pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER),
        pg_recovery.service.reconcile(PG_PROMOTION_ID, SECOND_PROMOTER),
    )

    assert first.state is second.state is PromotionState.PUBLISHED
    assert first.target_release_id == second.target_release_id
    async with pg_recovery.content_engine.connect() as connection:
        successor_count = (
            await connection.execute(
                sa.select(sa.func.count())
                .select_from(content_releases)
                .where(content_releases.c.previous_release_id == HEAD)
            )
        ).scalar_one()
    assert successor_count == 1


@pytest.mark.pg
@pytest.mark.asyncio
async def test_postgresql_terminal_replay_survives_role_and_draft_revocation(
    pg_recovery,
) -> None:
    published = await pg_recovery.service.reconcile(PG_PROMOTION_ID, PG_PROMOTER)
    async with pg_recovery.admin_engine.begin() as connection:
        await connection.execute(
            sa.update(role_bindings)
            .where(role_bindings.c.id == "role-promoter")
            .values(revoked_by="owner", revoked_at=NOW)
        )
        await connection.execute(
            sa.update(content_drafts)
            .where(content_drafts.c.id == "draft-pg-1")
            .values(state="REJECTED", draft_version=2)
        )
    actor_without_role = AdminPrincipal("promoter", frozenset())

    replay = await pg_recovery.service.promote(
        pg_promotion_command(),
        actor_without_role,
        "publish-pg-1",
    )

    assert replay == published
    with pytest.raises(AdminApiError) as reused:
        await pg_recovery.service.promote(
            PromotionCommand(
                environment="staging",
                draft_id="draft-pg-1",
                draft_version=1,
                expected_release_id="release-99999999999999999999999999999999",
            ),
            actor_without_role,
            "publish-pg-1",
        )
    assert reused.value.code == "IDEMPOTENCY_KEY_REUSED"

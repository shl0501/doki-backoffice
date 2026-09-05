from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.db.governance_repository import SqlGovernanceRepository
from app.db.schema import (
    admin_metadata,
    audit_events,
    idempotency_records,
    principals,
    role_bindings,
)
from app.services.bootstrap import (
    BootstrapConfigurationError,
    BootstrapDependencyUnavailable,
    bootstrap_initial_owner,
)
from app.services.governance import AdminRole, GovernanceService, PrincipalStatus
from app.services.reviews import request_fingerprint
from tests.pg_safety import require_destructive_test_database

NOW = datetime(2026, 9, 5, tzinfo=UTC)


@pytest_asyncio.fixture
async def pg_engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    await require_destructive_test_database(database_url, engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.run_sync(admin_metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.pg
@pytest.mark.asyncio
async def test_concurrent_empty_database_bootstrap_creates_one_owner_and_audit(
    pg_engine: AsyncEngine,
) -> None:
    ids = {"role": "role-bootstrap", "audit": "audit-bootstrap"}

    await asyncio.gather(
        *(
            bootstrap_initial_owner(
                pg_engine,
                "owner-1",
                clock=lambda: NOW,
                id_factory=ids.__getitem__,
            )
            for _ in range(2)
        )
    )

    async with pg_engine.connect() as connection:
        assert await connection.scalar(sa.select(sa.func.count()).select_from(principals)) == 1
        assert await connection.scalar(sa.select(sa.func.count()).select_from(role_bindings)) == 1
        assert await connection.scalar(sa.select(sa.func.count()).select_from(audit_events)) == 1
        principal = (
            await connection.execute(sa.select(principals))
        ).mappings().one()
        binding = (
            await connection.execute(sa.select(role_bindings))
        ).mappings().one()
    assert principal["actor_id"] == "owner-1" and principal["status"] == "ACTIVE"
    assert binding["role"] == "OWNER" and binding["granted_by"] == "owner-1"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_empty_database_bootstrap_fails_closed_without_owner(pg_engine: AsyncEngine) -> None:
    with pytest.raises(BootstrapConfigurationError, match="RQC_ADMIN_BOOTSTRAP_OWNER_ID"):
        await bootstrap_initial_owner(pg_engine, None)

    async with pg_engine.connect() as connection:
        assert await connection.scalar(sa.select(sa.func.count()).select_from(principals)) == 0


@pytest.mark.pg
@pytest.mark.asyncio
async def test_bootstrap_restart_and_historical_principal_are_not_reinitialized(
    pg_engine: AsyncEngine,
) -> None:
    await bootstrap_initial_owner(
        pg_engine,
        "owner-1",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-first",
    )
    await bootstrap_initial_owner(
        pg_engine,
        "different-owner",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-second",
    )

    async with pg_engine.begin() as connection:
        await connection.execute(sa.delete(role_bindings))
        await connection.execute(sa.delete(audit_events))
        await connection.execute(
            sa.update(principals)
            .where(principals.c.actor_id == "owner-1")
            .values(status="INACTIVE")
        )
    await bootstrap_initial_owner(
        pg_engine,
        "replacement-owner",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-replacement",
    )

    async with pg_engine.connect() as connection:
        actors = (await connection.execute(sa.select(principals.c.actor_id))).scalars().all()
        binding_count = await connection.scalar(
            sa.select(sa.func.count()).select_from(role_bindings)
        )
        audit_count = await connection.scalar(
            sa.select(sa.func.count()).select_from(audit_events)
        )
    assert actors == ["owner-1"]
    assert binding_count == audit_count == 0


@pytest.mark.pg
@pytest.mark.asyncio
async def test_bootstrap_rolls_back_principal_and_role_when_audit_fails(
    pg_engine: AsyncEngine,
) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            sa.text(
                """
                CREATE FUNCTION admin.reject_bootstrap_audit() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'injected bootstrap audit failure';
                END
                $$
                """
            )
        )
        await connection.execute(
            sa.text(
                """
                CREATE TRIGGER reject_bootstrap_audit
                BEFORE INSERT ON admin.audit_events
                FOR EACH ROW EXECUTE FUNCTION admin.reject_bootstrap_audit()
                """
            )
        )

    with pytest.raises(BootstrapDependencyUnavailable):
        await bootstrap_initial_owner(pg_engine, "owner-1", clock=lambda: NOW)

    async with pg_engine.connect() as connection:
        assert await connection.scalar(sa.select(sa.func.count()).select_from(principals)) == 0
        assert await connection.scalar(sa.select(sa.func.count()).select_from(role_bindings)) == 0
        assert await connection.scalar(sa.select(sa.func.count()).select_from(audit_events)) == 0


async def _seed_two_owners(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            sa.insert(principals),
            [
                {"actor_id": actor, "status": "ACTIVE", "created_at": NOW, "updated_at": NOW}
                for actor in ("owner-a", "owner-b")
            ],
        )
        await connection.execute(
            sa.insert(role_bindings),
            [
                {
                    "id": f"role-{actor}",
                    "actor_id": actor,
                    "role": "OWNER",
                    "granted_by": actor,
                    "granted_at": NOW,
                }
                for actor in ("owner-a", "owner-b")
            ],
        )


@pytest.mark.pg
@pytest.mark.asyncio
async def test_concurrent_owner_removal_paths_leave_one_active_owner(
    pg_engine: AsyncEngine,
) -> None:
    await _seed_two_owners(pg_engine)
    service = GovernanceService(SqlGovernanceRepository(pg_engine), clock=lambda: NOW)
    owner_a = AdminPrincipal("owner-a", frozenset({"OWNER"}))
    owner_b = AdminPrincipal("owner-b", frozenset({"OWNER"}))

    results = await asyncio.gather(
        service.revoke_role(
            owner_a,
            target_actor_id="owner-a",
            role=AdminRole.OWNER,
            reason="rotation",
            request_id="request-a",
            idempotency_key="owner-remove-a",
        ),
        service.change_principal_status(
            owner_b,
            target_actor_id="owner-b",
            status=PrincipalStatus.INACTIVE,
            reason="rotation",
            request_id="request-b",
            idempotency_key="owner-remove-b",
        ),
        return_exceptions=True,
    )

    failures = [item for item in results if isinstance(item, Exception)]
    assert len(failures) == 1
    assert getattr(failures[0], "code", None) == "LAST_ACTIVE_OWNER_CONFLICT"
    async with pg_engine.connect() as connection:
        active_owners = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(
                principals.join(
                    role_bindings,
                    principals.c.actor_id == role_bindings.c.actor_id,
                )
            )
            .where(
                principals.c.status == "ACTIVE",
                role_bindings.c.role == "OWNER",
                role_bindings.c.revoked_at.is_(None),
            )
        )
        assert active_owners == 1
        assert await connection.scalar(sa.select(sa.func.count()).select_from(audit_events)) == 1
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(idempotency_records))
            == 1
        )


@pytest.mark.pg
@pytest.mark.asyncio
async def test_concurrent_same_role_grant_replays_one_audited_commit(
    pg_engine: AsyncEngine,
) -> None:
    await bootstrap_initial_owner(
        pg_engine,
        "owner-1",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-bootstrap",
    )
    sequence = iter(range(100))
    service = GovernanceService(
        SqlGovernanceRepository(pg_engine),
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-{next(sequence)}",
    )
    owner = AdminPrincipal("owner-1", frozenset({"OWNER"}))

    first, second = await asyncio.gather(
        *(
            service.grant_role(
                owner,
                target_actor_id="author-1",
                role=AdminRole.AUTHOR,
                reason="onboarding",
                request_id="request-1",
                idempotency_key="grant-author-1",
            )
            for _ in range(2)
        )
    )

    assert first == second
    async with pg_engine.connect() as connection:
        roles = (
            await connection.execute(
                sa.select(role_bindings.c.role).where(role_bindings.c.actor_id == "author-1")
            )
        ).scalars().all()
        rbac_audits = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(audit_events)
            .where(audit_events.c.target_id == "author-1")
        )
        claims = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(idempotency_records)
            .where(idempotency_records.c.operation == "CHANGE_ROLE")
        )
    assert roles == ["AUTHOR"]
    assert rbac_audits == 1
    assert claims == 1


@pytest.mark.pg
@pytest.mark.asyncio
async def test_role_change_rejects_changed_idempotency_reuse_and_rolls_back_conflicts(
    pg_engine: AsyncEngine,
) -> None:
    await bootstrap_initial_owner(
        pg_engine,
        "owner-1",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-bootstrap",
    )
    service = GovernanceService(SqlGovernanceRepository(pg_engine), clock=lambda: NOW)
    owner = AdminPrincipal("owner-1", frozenset({"OWNER"}))
    await service.grant_role(
        owner,
        target_actor_id="author-1",
        role=AdminRole.AUTHOR,
        reason="onboarding",
        request_id="request-1",
        idempotency_key="grant-author-1",
    )

    with pytest.raises(AdminApiError) as changed_reuse:
        await service.grant_role(
            owner,
            target_actor_id="author-1",
            role=AdminRole.REVIEWER,
            reason="different request",
            request_id="request-2",
            idempotency_key="grant-author-1",
        )
    assert getattr(changed_reuse.value, "code", None) == "IDEMPOTENCY_KEY_REUSED"

    with pytest.raises(AdminApiError) as binding_conflict:
        await service.grant_role(
            owner,
            target_actor_id="author-1",
            role=AdminRole.AUTHOR,
            reason="duplicate binding",
            request_id="request-3",
            idempotency_key="grant-author-conflict",
        )
    assert getattr(binding_conflict.value, "code", None) == "ROLE_BINDING_CONFLICT"

    async with pg_engine.connect() as connection:
        claims = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(idempotency_records)
            .where(idempotency_records.c.operation == "CHANGE_ROLE")
        )
        audits = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(audit_events)
            .where(audit_events.c.target_id == "author-1")
        )
    assert claims == audits == 1


@pytest.mark.pg
@pytest.mark.asyncio
async def test_role_change_reports_an_unfinished_matching_idempotency_claim(
    pg_engine: AsyncEngine,
) -> None:
    await bootstrap_initial_owner(
        pg_engine,
        "owner-1",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-bootstrap",
    )
    payload = {"action": "GRANT", "role": "AUTHOR", "reason": "onboarding"}
    request_hash = request_fingerprint(
        "CHANGE_ROLE",
        "owner-1",
        "author-1:AUTHOR:GRANT",
        payload,
    )
    async with pg_engine.begin() as connection:
        await connection.execute(
            sa.insert(idempotency_records).values(
                id="idem-unfinished",
                actor_id="owner-1",
                operation="CHANGE_ROLE",
                idempotency_key="grant-author-unfinished",
                request_hash=request_hash,
                state="IN_PROGRESS",
                created_at=NOW,
            )
        )

    service = GovernanceService(SqlGovernanceRepository(pg_engine), clock=lambda: NOW)
    with pytest.raises(AdminApiError) as unfinished:
        await service.grant_role(
            AdminPrincipal("owner-1", frozenset({"OWNER"})),
            target_actor_id="author-1",
            role=AdminRole.AUTHOR,
            reason="onboarding",
            request_id="request-1",
            idempotency_key="grant-author-unfinished",
        )
    assert getattr(unfinished.value, "code", None) == "IDEMPOTENCY_IN_PROGRESS"

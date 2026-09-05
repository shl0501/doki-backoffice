from __future__ import annotations

import os
import re
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings
from app.db.schema import audit_events, principals, role_bindings
from app.main import create_app
from app.services.bootstrap import BootstrapConfigurationError
from tests.pg_safety import require_destructive_test_database

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]

DISPOSABLE_DATABASE = re.compile(r"rqc_test_[a-z0-9]+")


def _role_url(variable: str, expected_role: str) -> str:
    raw = os.environ.get(variable)
    if not raw:
        pytest.skip(f"{variable} is not configured")
    parsed = make_url(raw)
    if DISPOSABLE_DATABASE.fullmatch(parsed.database or "") is None:
        pytest.fail(f"{variable} must target a disposable rqc_test_* database")
    if parsed.username != expected_role:
        pytest.fail(f"{variable} must use {expected_role}")
    return raw


@pytest_asyncio.fixture
async def startup_role_urls() -> AsyncIterator[tuple[str, str]]:
    admin_url = _role_url("RQC_ADMIN_DATABASE_URL", "rqc_admin")
    content_url = _role_url("RQC_CONTENT_DATABASE_URL", "rqc_content")
    owner_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not owner_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    databases = {
        make_url(owner_url).database,
        make_url(admin_url).database,
        make_url(content_url).database,
    }
    if len(databases) != 1:
        pytest.fail("startup fixture roles must target the same disposable database")

    owner_engine = create_async_engine(owner_url)
    await require_destructive_test_database(owner_url, owner_engine)
    try:
        async with owner_engine.begin() as connection:
            required_relations = await connection.execute(
                sa.text(
                    "SELECT to_regclass(name) FROM unnest(ARRAY["
                    "'admin.principals', 'admin.role_bindings', "
                    "'admin.audit_events', 'public.alembic_version']) AS name"
                )
            )
            if any(relation is None for relation in required_relations.scalars()):
                pytest.fail("startup fixture requires the migrated Admin schema")
            await connection.execute(sa.text("TRUNCATE TABLE admin.principals CASCADE"))
            await connection.execute(sa.text("GRANT USAGE ON SCHEMA admin TO rqc_admin"))
            await connection.execute(
                sa.text(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                    "IN SCHEMA admin TO rqc_admin"
                )
            )
            await connection.execute(
                sa.text(
                    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA admin TO rqc_admin"
                )
            )
            await connection.execute(sa.text("GRANT USAGE ON SCHEMA public TO rqc_admin"))
            await connection.execute(
                sa.text("GRANT SELECT ON TABLE public.alembic_version TO rqc_admin")
            )
        yield admin_url, content_url
    finally:
        await owner_engine.dispose()


def _configure_documented_environment(
    monkeypatch: pytest.MonkeyPatch,
    admin_url: str,
    content_url: str,
    *,
    bootstrap_owner: str | None,
) -> None:
    values = {
        "ADMIN_DATABASE_URL": admin_url,
        "CONTENT_DATABASE_URL": content_url,
        "CONTENT_ENVIRONMENT": "test",
        "API_SVC_BASE_URL": "http://api-svc:8000",
        "API_SVC_ADMIN_TOKEN": "integration-token",
        "JWT_SECRET": "integration-jwt-secret-at-least-32-characters",
        "DEBUG": "false",
        "ALLOWED_HOSTS": "test,localhost",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    if bootstrap_owner is None:
        monkeypatch.delenv("RQC_ADMIN_BOOTSTRAP_OWNER_ID", raising=False)
    else:
        monkeypatch.setenv("RQC_ADMIN_BOOTSTRAP_OWNER_ID", bootstrap_owner)


async def test_real_lifespan_fails_closed_on_empty_admin_without_documented_bootstrap(
    startup_role_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url, content_url = startup_role_urls
    _configure_documented_environment(
        monkeypatch,
        admin_url,
        content_url,
        bootstrap_owner=None,
    )
    app = create_app(settings=Settings())

    with pytest.raises(BootstrapConfigurationError, match="RQC_ADMIN_BOOTSTRAP_OWNER_ID"):
        async with app.router.lifespan_context(app):
            pass

    observer = create_async_engine(admin_url)
    try:
        async with observer.connect() as connection:
            assert await connection.scalar(sa.select(sa.func.count()).select_from(principals)) == 0
    finally:
        await observer.dispose()


async def test_real_lifespan_bootstraps_one_owner_then_restarts_without_bootstrap_setting(
    startup_role_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url, content_url = startup_role_urls
    _configure_documented_environment(
        monkeypatch,
        admin_url,
        content_url,
        bootstrap_owner="startup-owner",
    )
    app = create_app(settings=Settings())

    async with app.router.lifespan_context(app):
        async with app.state.database_engines.admin.connect() as connection:
            assert (await connection.execute(sa.text("SELECT current_user"))).scalar_one() == (
                "rqc_admin"
            )
            principal = (await connection.execute(sa.select(principals))).mappings().one()
            binding = (await connection.execute(sa.select(role_bindings))).mappings().one()
            audit = (await connection.execute(sa.select(audit_events))).mappings().one()
            assert principal["actor_id"] == "startup-owner"
            assert principal["status"] == "ACTIVE"
            assert binding["actor_id"] == "startup-owner"
            assert binding["role"] == "OWNER"
            assert audit["action"] == "ROLE_GRANTED"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health")).json() == {
                "status": "ok",
                "service": "backoffice-chat-svc",
            }

    monkeypatch.delenv("RQC_ADMIN_BOOTSTRAP_OWNER_ID")
    restarted = create_app(settings=Settings())
    async with restarted.router.lifespan_context(restarted):
        async with restarted.state.database_engines.admin.connect() as connection:
            assert await connection.scalar(sa.select(sa.func.count()).select_from(principals)) == 1
            assert (
                await connection.scalar(sa.select(sa.func.count()).select_from(role_bindings)) == 1
            )

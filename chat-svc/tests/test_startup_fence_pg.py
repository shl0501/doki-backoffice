from __future__ import annotations

import os
import re
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings
from app.main import create_app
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


async def test_real_lifespan_schema_fence_runs_as_rqc_admin(
    startup_role_urls: tuple[str, str],
) -> None:
    admin_url, content_url = startup_role_urls
    settings = Settings(
        debug=False,
        admin_database_url=admin_url,
        admin_bootstrap_owner_id="startup-owner",
        content_database_url=content_url,
        content_environment="test",
        expected_alembic_revision="0004_authoring_workspace",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="integration-token",
        jwt_secret="integration-jwt-secret-at-least-32-characters",
        allowed_hosts="test",
    )
    app = create_app(settings=settings)

    async with app.router.lifespan_context(app):
        async with app.state.database_engines.admin.connect() as connection:
            assert (await connection.execute(sa.text("SELECT current_user"))).scalar_one() == (
                "rqc_admin"
            )

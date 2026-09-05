from __future__ import annotations

import os
import re

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url

from app.config import Settings
from app.main import create_app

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


async def test_real_lifespan_schema_fence_runs_as_rqc_admin() -> None:
    admin_url = _role_url("RQC_ADMIN_DATABASE_URL", "rqc_admin")
    content_url = _role_url("RQC_CONTENT_DATABASE_URL", "rqc_content")
    settings = Settings(
        debug=False,
        admin_database_url=admin_url,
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

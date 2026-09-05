from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.api.auth import AdminPrincipal, require_roles, verify_bearer_token
from app.api.errors import AdminApiError, error_payload
from app.config import DEV_JWT_SECRET, Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(
        admin_database_url="postgresql+asyncpg://admin:password@localhost/admin",
        content_database_url="postgresql+asyncpg://content:password@localhost/content",
        content_environment="staging",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
    )


@pytest.mark.asyncio
async def test_health_reports_service_name(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/health")).json() == {
            "status": "ok",
            "service": "backoffice-chat-svc",
        }


@pytest.mark.asyncio
async def test_lifespan_checks_admin_schema_and_disposes_both_pools(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    connection = Mock()
    connection.run_sync = AsyncMock()
    connect_context = AsyncMock()
    connect_context.__aenter__.return_value = connection
    engines = Mock()
    engines.admin.connect.return_value = connect_context
    engines.dispose = AsyncMock()
    monkeypatch.setattr("app.main.create_database_engines", Mock(return_value=engines))
    app = create_app(settings=settings)

    async with app.router.lifespan_context(app):
        assert app.state.database_engines is engines

    connection.run_sync.assert_awaited_once()
    assert connection.run_sync.await_args.kwargs == {
        "expected_revision": "0004_authoring_workspace"
    }
    engines.dispose.assert_awaited_once_with()


def test_admin_error_envelope_contains_only_safe_stable_fields():
    error = AdminApiError("AUTHORING_PROJECT_NOT_FOUND", "프로젝트 없음", False, {}, 404)

    assert error_payload(error) == {
        "error": {
            "code": "AUTHORING_PROJECT_NOT_FOUND",
            "message": "프로젝트 없음",
            "retryable": False,
            "details": {},
        }
    }


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"admin_database_url": ""}, "ADMIN_DATABASE_URL"),
        ({"content_database_url": ""}, "CONTENT_DATABASE_URL"),
        ({"jwt_secret": DEV_JWT_SECRET}, "JWT_SECRET"),
        ({"allowed_hosts": ""}, "ALLOWED_HOSTS"),
    ],
)
def test_production_rejects_unsafe_settings(settings: Settings, override: dict, message: str):
    values = settings.model_dump()
    values.update(debug=False, jwt_secret="x" * 32, allowed_hosts="chat-admin.example.com")
    values.update(override)

    with pytest.raises(ValidationError, match=message):
        Settings(**values)


def test_content_environment_is_required_and_cannot_silently_default():
    with pytest.raises(ValidationError, match="content_environment"):
        Settings(
            admin_database_url="postgresql+asyncpg://admin:password@localhost/admin",
            content_database_url="postgresql+asyncpg://content:password@localhost/content",
            api_svc_base_url="http://api-svc:8000",
            api_svc_admin_token="internal-token",
        )


@pytest.mark.asyncio
async def test_bearer_verification_returns_active_principal_roles():
    connection = Mock()
    connection.execute = AsyncMock()
    result = Mock()
    connection.execute.return_value = result
    result.mappings.return_value.first.return_value = {
        "actor_id": "author-1",
        "status": "ACTIVE",
        "roles": ["AUTHOR", "REVIEWER"],
    }

    principal = await verify_bearer_token("trusted-token", "trusted-token", "author-1", connection)
    assert principal == AdminPrincipal(actor_id="author-1", roles=frozenset({"AUTHOR", "REVIEWER"}))


def test_role_guard_rejects_missing_explicit_role():
    principal = AdminPrincipal(actor_id="author-1", roles=frozenset({"AUTHOR"}))

    with pytest.raises(AdminApiError) as exc_info:
        require_roles(principal, "REVIEWER")

    assert exc_info.value.code == "ADMIN_FORBIDDEN"

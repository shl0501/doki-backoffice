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
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        debug=True,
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
    bootstrap = AsyncMock()
    monkeypatch.setattr("app.main.bootstrap_initial_owner", bootstrap)
    app = create_app(settings=settings)

    async with app.router.lifespan_context(app):
        assert app.state.database_engines is engines

    connection.run_sync.assert_awaited_once()
    assert connection.run_sync.await_args.kwargs == {
        "expected_revision": "0028_authoring_project_locale"
    }
    bootstrap.assert_awaited_once_with(engines.admin, None)
    engines.dispose.assert_awaited_once_with()


def test_bootstrap_owner_uses_the_legacy_cutover_environment_name(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("RQC_ADMIN_BOOTSTRAP_OWNER_ID", "owner-1")

    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        debug=True,
    )

    assert settings.admin_bootstrap_owner_id == "owner-1"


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
            admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
            content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
            api_svc_base_url="http://api-svc:8000",
            api_svc_admin_token="internal-token",
        )


@pytest.mark.parametrize(
    "content_database_url",
    [
        # Identical URL.
        "postgresql+asyncpg://rqc_admin:admin-super-secret-review@chat-db:5432/rqc",
        # Same role hidden behind a different password.
        "postgresql+asyncpg://rqc_admin:content-super-secret-review@chat-db:5432/rqc",
        # Correct role pointed at a different database.
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/other",
        # Correct role pointed at a different host or port.
        "postgresql+asyncpg://rqc_content:content-super-secret-review@other-db:5432/rqc",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5433/rqc",
        # The right username on a different database family is still unsafe.
        "mysql+pymysql://rqc_content:content-super-secret-review@chat-db:5432/rqc",
        # SQLAlchemy applies these query values after parsing the URL authority.
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?host=other-db",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?hostaddr=127.0.0.2",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?port=5433",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?database=other",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?dbname=other",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?user=rqc_admin",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?password=query-super-secret-review",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?service=other",
        # Even a non-identity option is rejected unless it is explicitly allowlisted.
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?application_name=authoring",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?ssl=disable",
        "postgresql+asyncpg://rqc_content:content-super-secret-review@chat-db:5432/rqc?ssl=require&ssl=verify-full",
    ],
)
def test_database_urls_reject_role_aliases_and_different_targets_without_secret_leaks(
    content_database_url: str,
) -> None:
    with pytest.raises(ValidationError) as raised:
        Settings(
            debug=False,
            admin_database_url=(
                "postgresql+asyncpg://rqc_admin:admin-super-secret-review@chat-db:5432/rqc"
            ),
            content_database_url=content_database_url,
            content_environment="production",
            api_svc_base_url="http://api-svc:8000",
            api_svc_admin_token="internal-token",
            jwt_secret="x" * 32,
            allowed_hosts="chat-admin.example.com",
        )

    rendered = str(raised.value)
    assert "DATABASE_URL" in rendered
    assert "admin-super-secret-review" not in rendered
    assert "content-super-secret-review" not in rendered
    assert "query-super-secret-review" not in rendered


def test_database_urls_normalize_postgres_host_and_default_port() -> None:
    settings = Settings(
        debug=False,
        admin_database_url=("postgresql+asyncpg://rqc_admin:admin-secret@CHAT-DB./rqc"),
        content_database_url=("postgresql+asyncpg://rqc_content:content-secret@chat-db:5432/rqc"),
        content_environment="production",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        jwt_secret="x" * 32,
        allowed_hosts="chat-admin.example.com",
    )

    assert settings.admin_database_url.endswith("@CHAT-DB./rqc")


@pytest.mark.parametrize("ssl_mode", ("require", "verify-ca", "verify-full"))
def test_database_urls_allow_only_the_explicit_tls_query_option(ssl_mode: str) -> None:
    settings = Settings(
        debug=False,
        admin_database_url=(
            f"postgresql+asyncpg://rqc_admin:admin-secret@chat-db:5432/rqc?ssl={ssl_mode}"
        ),
        content_database_url=(
            f"postgresql+asyncpg://rqc_content:content-secret@chat-db:5432/rqc?ssl={ssl_mode}"
        ),
        content_environment="production",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        jwt_secret="x" * 32,
        allowed_hosts="chat-admin.example.com",
    )

    assert settings.admin_database_url.endswith(f"?ssl={ssl_mode}")


@pytest.mark.parametrize(
    "override",
    [
        {"admin_database_url": "postgresql+asyncpg://author:secret@chat-db:5432/rqc"},
        {"content_database_url": "postgresql+asyncpg://publisher:secret@chat-db:5432/rqc"},
    ],
)
def test_database_urls_require_the_binding_role_identities(override: dict[str, str]) -> None:
    values = {
        "admin_database_url": "postgresql+asyncpg://rqc_admin:secret@chat-db:5432/rqc",
        "content_database_url": "postgresql+asyncpg://rqc_content:secret@chat-db:5432/rqc",
        "content_environment": "production",
        "api_svc_base_url": "http://api-svc:8000",
        "api_svc_admin_token": "internal-token",
    }
    values.update(override)

    with pytest.raises(ValidationError, match="distinct rqc_admin and rqc_content roles"):
        Settings(**values)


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

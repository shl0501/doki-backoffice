"""FastAPI assembly for the backoffice chat authoring service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.errors import AdminApiError, admin_api_error_handler
from app.config import Settings, get_settings
from app.db.schema import assert_schema_contract
from app.db.session import create_database_engines


def create_app(
    settings: Settings | None = None,
    *,
    check_schema_on_startup: bool = True,
) -> FastAPI:
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engines = create_database_engines(resolved_settings)
        app.state.database_engines = engines
        try:
            if check_schema_on_startup:
                async with engines.admin.connect() as connection:
                    await connection.run_sync(
                        assert_schema_contract,
                        expected_revision=resolved_settings.expected_alembic_revision,
                    )
            yield
        finally:
            await engines.dispose()

    app = FastAPI(title=resolved_settings.app_name, lifespan=lifespan)
    app.add_exception_handler(AdminApiError, admin_api_error_handler)
    if resolved_settings.allowed_host_list:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=resolved_settings.allowed_host_list,
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": resolved_settings.app_name}

    return app

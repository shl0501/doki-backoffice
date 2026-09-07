"""FastAPI assembly for the backoffice chat authoring service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.errors import AdminApiError, admin_api_error_handler
from app.api.routes.authoring import router as authoring_router
from app.api.routes.governance import router as governance_router
from app.api.routes.promotions import router as promotions_router
from app.api.routes.reviews import router as reviews_router
from app.config import Settings, get_settings
from app.db.schema import assert_schema_contract
from app.db.session import create_database_engines
from app.services.bootstrap import bootstrap_initial_owner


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
            await bootstrap_initial_owner(
                engines.admin,
                resolved_settings.admin_bootstrap_owner_id,
            )
            yield
        finally:
            await engines.dispose()

    app = FastAPI(title=resolved_settings.app_name, lifespan=lifespan)
    app.state.settings = resolved_settings
    app.add_exception_handler(AdminApiError, admin_api_error_handler)

    async def request_validation_error_handler(request, _error):
        return await admin_api_error_handler(
            request,
            AdminApiError("ADMIN_INPUT_INVALID", "입력값이 올바르지 않습니다.", False, {}, 422),
        )

    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    if resolved_settings.allowed_host_list:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=resolved_settings.allowed_host_list,
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": resolved_settings.app_name}

    app.include_router(authoring_router)
    app.include_router(reviews_router)
    app.include_router(promotions_router)
    app.include_router(governance_router)

    return app

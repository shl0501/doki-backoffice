"""공장 넣기 서비스 — 시연용 캐릭터를 승인 없이 dev 에 넣고 지운다. 다른 어드민 경로는 없다."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.api.routes import factory_import
from app.config import get_settings
from app.logging_config import configure_logging
from app.services.factory_import import db
from app.services.factory_import.errors import FactoryImportError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(get_settings().debug)
    try:
        yield
    finally:
        await db.dispose()


def create_factory_import_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="dokilabs-factory-import",
        debug=False,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def enforce_host(request: Request, call_next):
        if request.url.path != "/health" and settings.allowed_host_list:
            host = request.headers.get("host", "").split(":", 1)[0].lower()
            if host not in settings.allowed_host_list:
                return PlainTextResponse("Invalid host header", status_code=400)
        return await call_next(request)

    @app.exception_handler(FactoryImportError)
    async def on_import_error(request: Request, exc: FactoryImportError):
        return JSONResponse(
            {"detail": {"code": exc.code, "message": exc.message}}, status_code=exc.status_code
        )

    app.include_router(factory_import.router)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app


app = create_factory_import_app()

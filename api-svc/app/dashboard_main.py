"""Publicly routed dashboard service: only reporting and login endpoints."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.routes import dashboard
from app.config import get_settings
from app.db.reporting import reporting_engine
from app.logging_config import configure_logging
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.auth import create_admin_token, verify_admin_password

logger = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(get_settings().debug)
    try:
        yield
    finally:
        if reporting_engine is not None:
            await reporting_engine.dispose()


def create_dashboard_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="dokilabs-dashboard",
        debug=settings.debug,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(SecurityHeadersMiddleware)

    @app.middleware("http")
    async def enforce_dashboard_host(request: Request, call_next):
        # ALB target health checks use the task's private IP as Host.
        if request.url.path != "/health" and settings.allowed_host_list:
            host = request.headers.get("host", "").split(":", 1)[0].lower()
            if host not in settings.allowed_host_list:
                return PlainTextResponse("Invalid host header", status_code=400)
        return await call_next(request)

    app.include_router(dashboard.router)
    app.include_router(dashboard.page_router)

    @app.post("/api/v1/admin/login")
    def login(body: LoginRequest):
        if not verify_admin_password(body.password):
            logger.warning("dashboard login failed")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="비밀번호가 올바르지 않습니다.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return {"access_token": create_admin_token(), "token_type": "bearer"}

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app


app = create_dashboard_app()

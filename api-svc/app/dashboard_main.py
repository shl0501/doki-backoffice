"""Publicly routed dashboard service: only reporting and login endpoints."""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.routes import (
    dashboard,
    dashboard_calls,
    dashboard_detail,
    dashboard_engagement,
    dashboard_global,
    dashboard_journeys,
)
from app.config import get_settings
from app.db.reporting import reporting_engine
from app.db.chat_reporting import chat_reporting_engine
from app.logging_config import configure_logging
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.auth import create_admin_token, verify_admin_password
from app.services.auth.login_rate_limit import LoginRateLimiter
from app.api.deps import require_admin
from app.services.dashboard_cache import dashboard_cache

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
        if chat_reporting_engine is not None:
            await chat_reporting_engine.dispose()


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
    app.state.login_limiter = LoginRateLimiter()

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
    app.include_router(dashboard_detail.router)
    app.include_router(dashboard_detail.page_router)
    app.include_router(dashboard_calls.router)
    app.include_router(dashboard_engagement.router)
    app.include_router(dashboard_global.router)
    app.include_router(dashboard_global.page_router)
    app.include_router(dashboard_journeys.router)
    app.include_router(dashboard_journeys.page_router)

    @app.post("/api/v1/admin/login")
    def login(body: LoginRequest, request: Request):
        # ALB appends the actual client address to X-Forwarded-For. The task
        # security group only admits traffic from the ALB.
        forwarded = request.headers.get("x-forwarded-for", "")
        client = forwarded.rsplit(",", 1)[-1].strip() if forwarded else request.client.host
        limiter = request.app.state.login_limiter
        retry_after = limiter.retry_after(client)
        if retry_after:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="잠시 후 다시 시도하세요.",
                headers={"Retry-After": str(retry_after)},
            )
        if not verify_admin_password(body.password):
            limiter.failed(client)
            logger.warning("dashboard login failed")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="비밀번호가 올바르지 않습니다.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        limiter.succeeded(client)
        return {"access_token": create_admin_token(), "token_type": "bearer"}

    @app.post("/api/v1/admin/dashboard/force-refresh")
    def force_refresh(body: LoginRequest, request: Request, _: None = Depends(require_admin)):
        forwarded = request.headers.get("x-forwarded-for", "")
        client = forwarded.rsplit(",", 1)[-1].strip() if forwarded else request.client.host
        limiter = request.app.state.login_limiter
        retry_after = limiter.retry_after(client)
        if retry_after:
            raise HTTPException(status_code=429, detail="잠시 후 다시 시도하세요.", headers={"Retry-After": str(retry_after)})
        if not verify_admin_password(body.password):
            limiter.failed(client)
            raise HTTPException(status_code=403, detail="비밀번호가 올바르지 않습니다.")
        limiter.succeeded(client)
        dashboard_cache.clear()
        return {"ok": True}

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app


app = create_dashboard_app()

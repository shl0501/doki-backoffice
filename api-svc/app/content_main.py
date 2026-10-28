"""Isolated character Shorts and post editor; no general admin or dashboard routes."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.routes import content_admin
from app.config import get_settings
from app.db.session import engine
from app.logging_config import configure_logging
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.auth import create_admin_token, verify_admin_password
from app.services.auth.login_rate_limit import LoginRateLimiter

logger = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(get_settings().debug)
    try:
        yield
    finally:
        await engine.dispose()


def create_content_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="dokilabs-content-admin", debug=False, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityHeadersMiddleware)
    app.state.login_limiter = LoginRateLimiter()

    @app.middleware("http")
    async def enforce_host(request: Request, call_next):
        if request.url.path != "/health" and settings.allowed_host_list:
            host = request.headers.get("host", "").split(":", 1)[0].lower()
            if host not in settings.allowed_host_list:
                return PlainTextResponse("Invalid host header", status_code=400)
        return await call_next(request)

    @app.post("/api/v1/content/login")
    def login(body: LoginRequest, request: Request):
        forwarded = request.headers.get("x-forwarded-for", "")
        client = forwarded.rsplit(",", 1)[-1].strip() if forwarded else request.client.host
        limiter = request.app.state.login_limiter
        retry_after = limiter.retry_after(client)
        if retry_after:
            raise HTTPException(429, "잠시 후 다시 시도하세요.", headers={"Retry-After": str(retry_after)})
        if not verify_admin_password(body.password):
            limiter.failed(client)
            logger.warning("content editor login failed")
            raise HTTPException(401, "비밀번호가 올바르지 않습니다.")
        limiter.succeeded(client)
        return {"access_token": create_admin_token(), "token_type": "bearer"}

    app.include_router(content_admin.router)
    app.include_router(content_admin.page_router)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app


app = create_content_app()

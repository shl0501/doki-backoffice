"""FastAPI assembly for the voice backoffice API (port 8788, contract v1)."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from app.api.auth import Auth
from app.api.cors import Cors
from app.api.errors import JsonResponse, install_error_handlers
from app.api.gate import ApiGateMiddleware
from app.api.paths import API_PREFIX
from app.api.routes.emotion_scripts import router as emotion_scripts_router
from app.api.routes.generation_jobs import router as generation_jobs_router
from app.api.routes.health import router as health_router
from app.api.routes.objects import router as objects_router
from app.api.routes.runs import router as runs_router
from app.api.routes.studio import router as studio_router
from app.api.routes.voice_designs import router as voice_designs_router
from app.api.routes.voices import router as voices_router
from app.clients.components import build_clients
from app.clients.components import log_startup as log_client_startup
from app.config import Settings, get_settings
from app.services.components import build_services
from app.storage.components import build_storage

logger = logging.getLogger(__name__)

AUTH_DISABLED_WARNING = (
    "API_TOKEN이 없어 인증을 끕니다. 런 기록·정답지·채점 결과를 그대로 내주고 "
    "발행·후보 청취(과금)도 열리니 로컬 밖에 열지 마세요."
)


def _log_startup(settings: Settings, auth: Auth) -> None:
    origins = ", ".join(settings.allowed_origins) or "(없음)"
    logger.info("voice backoffice API %s · 허용 오리진 %s", API_PREFIX, origins)
    log_client_startup(settings)
    if not auth.enabled:
        logger.warning(AUTH_DISABLED_WARNING)


def create_app(
    settings: Settings | None = None, *, storage: Any = None, clients: Any = None
) -> FastAPI:
    """Assemble the app. ``storage`` injects a ready :class:`app.storage.components.Storage`
    (tests); without it the lifespan checks DATABASE_URL/S3_BUCKET and builds one, failing startup
    when either is missing. ``clients`` injects :class:`app.clients.components.Clients` the same
    way, except that missing client settings only disable a path (the legacy backend warned and
    served on)."""

    resolved_settings = settings or get_settings()
    auth = Auth(resolved_settings.api_token)
    cors = Cors(resolved_settings.allowed_origins)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = app.state.storage is None
        if owned:
            app.state.storage = build_storage(resolved_settings)
        app.state.catalog = app.state.storage
        owns_clients = app.state.clients is None
        if owns_clients:
            app.state.clients = build_clients(resolved_settings)
        # Services need the voice ledger; a storage stub without one leaves those paths at 501.
        if getattr(app.state.storage, "voice_ledger", None) is not None:
            services = build_services(app.state.storage, app.state.clients)
            app.state.publisher = services.publisher
            app.state.audition = services.audition
            app.state.voice_design = services.voice_design
        _log_startup(resolved_settings, auth)
        try:
            yield
        finally:
            app.state.publisher = None
            app.state.audition = None
            app.state.voice_design = None
            if owns_clients:
                await app.state.clients.close()
                app.state.clients = None
            if owned:
                await app.state.storage.close()
                app.state.storage = None
                app.state.catalog = None

    app = FastAPI(
        title="voice-backoffice",
        lifespan=lifespan,
        default_response_class=JsonResponse,
        redirect_slashes=False,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = resolved_settings
    app.state.auth = auth
    app.state.storage = storage
    # Outbound clients (product API, Fish key, api-svc). Assembled at startup like storage.
    app.state.clients = clients
    # Wired at startup (catalog) or by later tasks; health reports them as not wired while None.
    app.state.catalog = None
    app.state.publisher = None
    app.state.audition = None
    app.state.voice_design = None

    secrets = resolved_settings.secret_values()
    install_error_handlers(app, secrets=secrets)
    app.add_middleware(ApiGateMiddleware, cors=cors, auth=auth, secrets=secrets)

    app.include_router(health_router)
    app.include_router(objects_router)
    app.include_router(runs_router)
    app.include_router(generation_jobs_router)
    app.include_router(voices_router)
    app.include_router(voice_designs_router)
    app.include_router(emotion_scripts_router)
    app.include_router(studio_router)
    return app

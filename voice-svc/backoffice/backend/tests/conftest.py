from collections.abc import Callable, Iterable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "test-api-token-value"
ALLOWED_ORIGIN = "http://localhost:5173"
AUTH_HEADER = {"Authorization": f"Bearer {TOKEN}"}

# Settings read these from the process environment; tests must not inherit a developer's shell.
_SETTINGS_ENV_KEYS = (
    "APP_ENV",
    "API_TOKEN",
    "ALLOWED_ORIGINS",
    "PORT",
    "DATABASE_URL",
    "DATABASE_POOL_SIZE",
    "S3_BUCKET",
    "S3_REGION",
    "S3_ENDPOINT",
    "S3_FORCE_PATH_STYLE",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
    "VOICE_SVC_BASE",
    "EMOTION_VOICE_SERVER",
    "VOICE_SVC_BACKOFFICE_TOKEN",
    "FISH_AUDIO_API_KEY",
    "OPENAI_API_KEY",
    "API_SVC_BASE_URL",
    "API_SVC_ADMIN_TOKEN",
    "VOICE_WORK_ROOT",
    "FFMPEG_PATH",
    "FFPROBE_PATH",
    "FFMPEG_FONT_PATH",
    "VOICE_ML_CACHE_DIR",
)


@pytest.fixture(autouse=True)
def isolated_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _SETTINGS_ENV_KEYS:
        # setenv first so monkeypatch restores the original state even when a test (or the env
        # overlay under test) writes the key again.
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)


class StubStorage:
    """Stands in for app.storage.components.Storage so the app lifespan runs without Postgres/S3."""

    engine = "stub"

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def build_app(
    *,
    api_token: str | None = TOKEN,
    allowed_origins: Iterable[str] = (ALLOWED_ORIGIN,),
    storage: object | None = None,
) -> FastAPI:
    return create_app(
        Settings(api_token=api_token, allowed_origins=list(allowed_origins)),
        storage=storage if storage is not None else StubStorage(),
    )


@pytest.fixture
def make_client() -> Callable[..., TestClient]:
    def factory(
        *,
        api_token: str | None = TOKEN,
        allowed_origins: Iterable[str] = (ALLOWED_ORIGIN,),
        configure: Callable[[FastAPI], None] | None = None,
    ) -> TestClient:
        app = build_app(api_token=api_token, allowed_origins=allowed_origins)
        if configure is not None:
            configure(app)
        return TestClient(app)

    return factory

"""Storage settings, the startup configuration check and app wiring (no Postgres, no S3)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.errors import redact_secrets
from app.config import DEFAULT_DATABASE_POOL_SIZE, Settings, database_url_password
from app.db.session import to_async_database_url, to_asyncpg_dsn
from app.main import create_app
from app.storage.components import (
    StorageConfigError,
    assert_storage_config,
    build_storage,
    missing_storage_settings,
)
from tests.conftest import StubStorage

# Fake credentials used only inside this test module.
FAKE_PASSWORD = "fake-db-password-123"
FAKE_URL = f"postgres://voice_user:{FAKE_PASSWORD}@localhost:5434/voice_backoffice"
FAKE_ACCESS_KEY = "fake-access-key-id"
FAKE_SECRET_KEY = "fake-secret-access-key"


def full_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": FAKE_URL,
        "s3_bucket": "voice-backoffice",
        "s3_access_key_id": FAKE_ACCESS_KEY,
        "s3_secret_access_key": FAKE_SECRET_KEY,
    }
    values.update(overrides)
    return Settings(**values)


def test_storage_settings_read_the_legacy_env_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    monkeypatch.setenv("DATABASE_POOL_SIZE", "8")
    monkeypatch.setenv("S3_BUCKET", "bucket-a")
    monkeypatch.setenv("S3_REGION", "ap-northeast-2")
    monkeypatch.setenv("S3_ENDPOINT", "http://localhost:9010")
    monkeypatch.setenv("S3_FORCE_PATH_STYLE", "true")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", FAKE_ACCESS_KEY)
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", FAKE_SECRET_KEY)

    settings = Settings()

    assert settings.database_url_value == FAKE_URL
    assert settings.database_pool_size == 8
    assert settings.s3_bucket == "bucket-a"
    assert settings.s3_region_value == "ap-northeast-2"
    assert settings.s3_endpoint_value == "http://localhost:9010"
    assert settings.s3_path_style is True
    assert settings.s3_access_key_id_value == FAKE_ACCESS_KEY
    assert settings.s3_secret_access_key_value == FAKE_SECRET_KEY


def test_storage_setting_defaults_and_empty_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("S3_REGION", "")
    monkeypatch.setenv("S3_FORCE_PATH_STYLE", "TRUE")
    settings = Settings()
    assert settings.has_database_config is False
    assert settings.has_object_store_config is False
    assert settings.database_pool_size == DEFAULT_DATABASE_POOL_SIZE == 5
    assert settings.s3_region_value == "us-east-1"
    assert settings.s3_endpoint_value is None
    # Only the exact string "true" enables path style, like the legacy `=== "true"`.
    assert settings.s3_path_style is False


@pytest.mark.parametrize("raw", ["0", "-1", "abc"])
def test_pool_size_must_be_a_positive_integer(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("DATABASE_POOL_SIZE", raw)
    with pytest.raises(ValidationError):
        Settings()


def test_secrets_stay_out_of_repr_and_are_listed_for_redaction() -> None:
    settings = full_settings(api_token="fake-api-token")
    shown = repr(settings) + str(settings)
    for secret in (FAKE_PASSWORD, FAKE_ACCESS_KEY, FAKE_SECRET_KEY, "fake-api-token"):
        assert secret not in shown
    assert set(settings.secret_values()) == {
        "fake-api-token",
        FAKE_URL,
        FAKE_PASSWORD,
        FAKE_ACCESS_KEY,
        FAKE_SECRET_KEY,
    }
    assert FAKE_PASSWORD not in redact_secrets(
        f"failed to reach {FAKE_URL}", settings.secret_values()
    )
    assert database_url_password("postgres://u:p%40ss@h:1/d") == "p@ss"
    assert database_url_password(None) is None


def test_assert_storage_config_names_every_missing_setting() -> None:
    with pytest.raises(StorageConfigError, match="DATABASE_URL, S3_BUCKET"):
        assert_storage_config(Settings())
    with pytest.raises(StorageConfigError) as only_bucket:
        assert_storage_config(Settings(database_url=FAKE_URL))
    assert "S3_BUCKET" in str(only_bucket.value) and "DATABASE_URL" not in str(only_bucket.value)
    assert missing_storage_settings(Settings(s3_bucket="b")) == ["DATABASE_URL"]
    assert_storage_config(full_settings())
    assert "docker compose up -d" in str(only_bucket.value)


def test_database_url_conversion_keeps_credentials_out_of_errors() -> None:
    assert to_async_database_url("postgres://u:p@localhost:5434/db") == (
        "postgresql+asyncpg://u:p@localhost:5434/db"
    )
    assert to_async_database_url("postgresql://u:p@h:5432/db?sslmode=require") == (
        "postgresql+asyncpg://u:p@h:5432/db?ssl=require"
    )
    assert to_asyncpg_dsn("postgres://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"
    with pytest.raises(ValueError) as raised:
        to_async_database_url(f"mysql://u:{FAKE_PASSWORD}@h/db")
    assert FAKE_PASSWORD not in str(raised.value)


def test_app_startup_fails_loudly_without_storage_settings() -> None:
    app = create_app(Settings(api_token="t"))
    with pytest.raises(StorageConfigError, match="DATABASE_URL, S3_BUCKET"):
        with TestClient(app):
            pass


def test_app_startup_wires_storage_and_health_reports_pg() -> None:
    # Pool and S3 client are lazy: no connection is opened by startup or /health.
    app = create_app(full_settings(api_token="t"))
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json()["storage"] == "pg"
        storage = app.state.storage
        assert storage.engine == "pg"
        assert storage.runs.engine == "pg"
        assert storage.database.engine.pool.size() == DEFAULT_DATABASE_POOL_SIZE
    assert app.state.storage is None


def test_injected_storage_is_not_closed_by_the_app() -> None:
    stub = StubStorage()
    app = create_app(Settings(api_token="t"), storage=stub)
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json()["storage"] == "stub"
    assert stub.closed is False


def test_build_storage_uses_the_pool_size_setting() -> None:
    storage = build_storage(full_settings(database_pool_size=3))
    try:
        assert storage.database.engine.pool.size() == 3
        assert storage.objects.bucket == "voice-backoffice"
    finally:
        storage.objects.close()

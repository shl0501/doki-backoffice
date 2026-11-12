"""넣기 API 의 문 — 토큰 인증과 오류 응답 모양. DB·S3 없이 돈다."""

from __future__ import annotations

import httpx
import pytest

from app.config import get_settings
from app.factory_import_main import create_factory_import_app

TOKEN = "t" * 40


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "factory_import_token", TOKEN)
    transport = httpx.ASGITransport(app=create_factory_import_app())
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_requires_token(client):
    async with client:
        res = await client.post("/api/v1/factory-import/uploads", json={"characterId": 1, "files": []})
        assert res.status_code == 401
        res = await client.post(
            "/api/v1/factory-import/uploads",
            json={"characterId": 1, "files": []},
            headers={"X-Factory-Import-Token": "wrong"},
        )
        assert res.status_code == 401


async def test_disabled_without_configured_token(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "factory_import_token", "short")
    async with client:
        res = await client.get("/api/v1/factory-import/characters", headers={"X-Factory-Import-Token": "short"})
    assert res.status_code == 503


async def test_import_errors_are_reported_as_sentences(client):
    async with client:
        res = await client.post(
            "/api/v1/factory-import/uploads",
            json={"characterId": 1, "files": []},
            headers={"X-Factory-Import-Token": TOKEN},
        )
    assert res.status_code == 422
    assert res.json() == {"detail": {"code": "FACTORY_IMPORT_INVALID", "message": "올릴 파일이 없어요"}}


async def test_health_needs_no_token(client):
    async with client:
        assert (await client.get("/health")).json() == {"status": "ok"}

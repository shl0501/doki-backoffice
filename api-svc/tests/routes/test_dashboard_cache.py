import pytest
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.dashboard_main import app
from app.db.reporting import get_reporting_db
from app.services.dashboard_cache import DashboardCache, dashboard_cache


def test_cache_expires_and_does_not_reinsert_after_force_clear(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("app.services.dashboard_cache.time.monotonic", lambda: now[0])
    cache = DashboardCache(ttl_seconds=120, max_entries=2)
    generation = cache.generation()
    cache.put(("one",), {"count": 1}, generation)
    cached = cache.get(("one",))
    cached["count"] = 99
    assert cache.get(("one",)) == {"count": 1}
    cache.clear()
    cache.put(("one",), {"count": 2}, generation)
    assert cache.get(("one",)) is None
    cache.put(("two",), {"count": 2}, cache.generation())
    now[0] += 121
    assert cache.get(("two",)) is None


@pytest.mark.asyncio
async def test_force_refresh_requires_password_and_invalidates_cached_member(monkeypatch, admin_pw):
    class Result:
        def mappings(self):
            return self

        def first(self):
            return {"id": 42, "status": "active", "nickname": "test"}

    class Db:
        calls = 0

        async def execute(self, statement, params):
            self.calls += 1
            return Result()

    db = Db()

    async def override_db():
        yield db

    settings = get_settings()
    monkeypatch.setattr(settings, "debug", False)
    dashboard_cache.clear()
    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            url = "/api/v1/admin/dashboard/members/42"
            assert (await client.get(url, headers=auth)).status_code == 200
            assert (await client.get(url, headers=auth)).status_code == 200
            assert db.calls == 1
            force = "/api/v1/admin/dashboard/force-refresh"
            assert (await client.post(force, json={"password": admin_pw})).status_code == 401
            assert (await client.post(force, headers=auth, json={"password": "wrong"})).status_code == 403
            assert (await client.get(url, headers=auth)).status_code == 200
            assert db.calls == 1
            assert (await client.post(force, headers=auth, json={"password": admin_pw})).json() == {"ok": True}
            assert (await client.get(url, headers=auth)).status_code == 200
            assert db.calls == 2
    finally:
        dashboard_cache.clear()
        app.dependency_overrides.pop(get_reporting_db, None)

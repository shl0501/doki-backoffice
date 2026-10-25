from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.dashboard_main import app, create_dashboard_app


async def test_dedicated_dashboard_exposes_no_db_viewer_or_write_routes(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "testpw", raising=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        assert (await client.get("/admin/dashboard")).status_code == 200
        assert (await client.get("/api/v1/admin/db/tables")).status_code == 404
        assert (await client.get("/admin/actions")).status_code == 404
        assert (await client.get("/api/v1/admin/dashboard/overview")).status_code == 401
        token = (await client.post("/api/v1/admin/login", json={"password": "testpw"})).json()["access_token"]
        assert token


async def test_health_accepts_alb_target_host_but_dashboard_rejects_it(monkeypatch):
    monkeypatch.setattr(get_settings(), "allowed_hosts", "admin.internal.example.com", raising=False)
    secured_app = create_dashboard_app()
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://10.0.0.10") as client:
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/admin/dashboard")).status_code == 400
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://admin.internal.example.com") as client:
        assert (await client.get("/admin/dashboard")).status_code == 200


async def test_password_only_login_limits_failures_per_client(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "samplepass11!", raising=False)
    secured_app = create_dashboard_app()
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://localhost") as client:
        headers = {"X-Forwarded-For": "untrusted-prefix, 192.0.2.1"}
        for _ in range(5):
            response = await client.post("/api/v1/admin/login", json={"password": "wrong"}, headers=headers)
            assert response.status_code == 401
        response = await client.post("/api/v1/admin/login", json={"password": "samplepass11!"}, headers=headers)
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0

        other = await client.post("/api/v1/admin/login", json={"password": "samplepass11!"}, headers={"X-Forwarded-For": "192.0.2.2"})
        assert other.status_code == 200
        assert other.json()["access_token"]


async def test_password_only_login_clears_failures_after_success(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "samplepass11!", raising=False)
    secured_app = create_dashboard_app()
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://localhost") as client:
        for _ in range(4):
            assert (await client.post("/api/v1/admin/login", json={"password": "wrong"})).status_code == 401
        assert (await client.post("/api/v1/admin/login", json={"password": "samplepass11!"})).status_code == 200
        for _ in range(4):
            assert (await client.post("/api/v1/admin/login", json={"password": "wrong"})).status_code == 401

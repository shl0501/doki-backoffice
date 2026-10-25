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

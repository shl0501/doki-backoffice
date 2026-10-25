from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.dashboard_main import app
from app.db.reporting import get_reporting_db


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class ReportingDb:
    def __init__(self):
        self.statements = []

    async def execute(self, statement, params):
        self.statements.append((str(statement), params))
        return Rows([{"id": 9, "member_id": 42}, {"id": 8, "member_id": 41}, {"id": 7, "member_id": 40}])


@pytest.mark.asyncio
async def test_global_records_require_login_and_bound_date_cursor(admin_pw):
    db = ReportingDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            page = await client.get("/admin/members?view=all")
            assert page.status_code == 200
            assert "전체 기록" in page.text
            url = "/api/v1/admin/dashboard/records/feedback?start=2026-10-23&end=2026-10-24&status=guest&before_id=10&limit=2"
            assert (await client.get(url)).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            response = await client.get(url, headers=auth)
            assert response.json() == {"items": [{"id": 9, "member_id": 42}, {"id": 8, "member_id": 41}], "next_before_id": 8}
            assert (await client.get("/api/v1/admin/dashboard/records/other", headers=auth)).status_code == 404
            assert (await client.get("/api/v1/admin/dashboard/records/feedback?limit=101", headers=auth)).status_code == 422
            assert (await client.get("/api/v1/admin/dashboard/records/feedback?status=other", headers=auth)).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = db.statements[0]
    assert "FROM member_feedback f JOIN member m" in sql
    assert "f.id < :before_id" in sql and "m.status = :status" in sql
    assert "LIMIT :limit" in sql
    assert params["limit"] == 3 and params["before_id"] == 10 and params["status"] == "guest"
    assert params["start_ts"] == datetime(2026, 10, 22, 15, tzinfo=timezone.utc)
    assert params["end_ts"] == datetime(2026, 10, 24, 15, tzinfo=timezone.utc)

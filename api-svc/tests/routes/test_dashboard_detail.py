from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.dashboard_main import app
from app.db.reporting import get_reporting_db


class Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class ReadOnlyDb:
    def __init__(self):
        self.statements = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.statements.append((sql, params))
        if "FROM member m LEFT JOIN user_credit" in sql and "WHERE m.id" in sql:
            return Result([{"id": 42, "nickname": "tester", "status": "active"}])
        if "FROM credit_history" in sql:
            return Result([{"id": 20}, {"id": 19}, {"id": 18}])
        return Result([])


@pytest.mark.asyncio
async def test_member_detail_requires_auth_and_bounds_event_pages(admin_pw):
    db = ReadOnlyDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get("/api/v1/admin/dashboard/members/42")).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            assert (await client.get("/api/v1/admin/dashboard/members/42", headers=auth)).json()["id"] == 42
            response = await client.get(
                "/api/v1/admin/dashboard/members/42/events/credits?start=2026-10-23&end=2026-10-24&limit=2",
                headers=auth,
            )
            assert response.status_code == 200
            assert response.json() == {"items": [{"id": 20}, {"id": 19}], "next_before_id": 19}
            assert (await client.get("/api/v1/admin/dashboard/members/42/events/unknown", headers=auth)).status_code == 404
            assert (await client.get("/api/v1/admin/dashboard/members/42/events/credits?limit=101", headers=auth)).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = next((sql, params) for sql, params in db.statements if "FROM credit_history" in sql)
    assert "member_id = :member_id" in sql
    assert "LIMIT :limit" in sql
    assert params["member_id"] == 42
    assert params["limit"] == 3
    assert params["start_ts"] == datetime(2026, 10, 22, 15, tzinfo=timezone.utc)
    assert params["end_ts"] == datetime(2026, 10, 24, 15, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_detail_page_contains_no_data_without_login():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        page = await client.get("/admin/members")
        assert page.status_code == 200
        assert "회원별 기록" in page.text
        assert (await client.get("/api/v1/admin/dashboard/members")).status_code == 401

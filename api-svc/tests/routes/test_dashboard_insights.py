from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.dashboard_main import app
from app.db.reporting import get_reporting_db
from app.api.routes.dashboard import _locale_region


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
        sql = str(statement)
        self.statements.append((sql, params))
        if "WITH cohort AS MATERIALIZED" in sql:
            return Rows([
                {"status": "active", "preferred_locale": "en-US", "calls": 2, "clears": 1,
                 "passes": 1, "fails": 0, "feedback": 1, "paid_orders": 0, "credit_uses": 3},
                {"status": "active", "preferred_locale": "en-US", "calls": 0, "clears": 0,
                 "passes": 0, "fails": 0, "feedback": 0, "paid_orders": 1, "credit_uses": 0},
                {"status": "guest", "preferred_locale": None, "calls": 0, "clears": 0,
                 "passes": 0, "fails": 0, "feedback": 0, "paid_orders": 0, "credit_uses": 0},
            ])
        return Rows([{"transaction_type": "사용", "events": 3, "members": 1,
                      "amount": -90, "paid_amount": 0, "free_amount": -90}])


@pytest.mark.asyncio
async def test_insights_are_unique_member_rates_and_require_login(admin_pw):
    db = ReportingDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            url = "/api/v1/admin/dashboard/insights?start=2026-10-23&end=2026-10-24"
            assert (await client.get(url)).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            response = await client.get(url, headers=auth)
            assert response.status_code == 200
            data = response.json()
            assert data["cohorts"][0] == {
                "label": "active", "members": 2, "called": 1, "cleared": 1,
                "passed": 1, "failed": 0, "feedback": 1, "payers": 1, "credit_users": 1,
            }
            assert data["cohorts"][1]["members"] == 1
            assert data["locales"][0]["label"] == "en-US"
            assert data["regions"] == [
                {"region": "US", "members": 2, "active": 2, "guest": 0, "other": 0},
                {"region": "미상", "members": 1, "active": 0, "guest": 1, "other": 0},
            ]
            assert "실제 설치·거주 국가 아님" in data["region_source"]
            assert data["credit_flow"][0]["amount"] == "-90"
            assert (await client.get("/api/v1/admin/dashboard/insights?start=2026-10-25&end=2026-10-23", headers=auth)).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = db.statements[0]
    assert "JOIN cohort c" in sql and "p.status = 'PAID'" in sql
    assert "p.party_id" in sql and "h.party_id" in sql
    assert "count(DISTINCT party_id) AS members" in db.statements[1][0]
    assert params["start_ts"] == datetime(2026, 10, 22, 15, tzinfo=timezone.utc)
    assert params["end_ts"] == datetime(2026, 10, 24, 15, tzinfo=timezone.utc)


def test_region_requires_explicit_locale_region():
    assert _locale_region("ko-KR") == "KR"
    assert _locale_region("hi-IN") == "IN"
    assert _locale_region("en") == "미상"
    assert _locale_region(None) == "미상"

from datetime import date, datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes import dashboard_engagement
from app.dashboard_main import app
from app.db.reporting import get_reporting_db


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def one(self):
        return self.rows[0]


class ReportingDb:
    def __init__(self, answers):
        self.answers = answers
        self.statements = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.statements.append((sql, params))
        for marker, rows in self.answers:
            if marker in sql:
                return Rows(rows)
        raise AssertionError(f"unexpected query: {sql[:120]}")


async def _get(db, url, admin_pw):
    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get(url)).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 200, response.text
            return response.json()
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(dashboard_engagement, "_today", lambda: date(2026, 11, 12))


@pytest.mark.asyncio
async def test_retention_counts_only_fully_passed_days(admin_pw):
    db = ReportingDb([
        ("signup_day + 30", [
            {"signup_day": date(2026, 10, 1), "member_group": "active", "members": 10, "d1": 4, "d7": 2, "d30": 1},
            {"signup_day": date(2026, 10, 1), "member_group": "guest", "members": 5, "d1": 1, "d7": 0, "d30": 0},
            # 11-10 signups: D1 is 11-11 (passed), D7 and D30 are still ahead of 11-12.
            {"signup_day": date(2026, 11, 10), "member_group": "active", "members": 3, "d1": 2, "d7": 0, "d30": 0},
            # 11-11 signups: D1 is today, so nothing is observable yet.
            {"signup_day": date(2026, 11, 11), "member_group": "active", "members": 7, "d1": 0, "d7": 0, "d30": 0},
        ]),
        ("count(DISTINCT member_id) FILTER (WHERE day = :end_day)", [{"dau": 3, "wau": 9, "mau": 20}]),
        ("JOIN member m ON m.id = a.member_id", [
            {"day": date(2026, 11, 11), "member_group": "active", "members": 2},
            {"day": date(2026, 11, 11), "member_group": "guest", "members": 1},
        ]),
    ])
    data = await _get(db, "/api/v1/admin/dashboard/retention?start=2026-10-01&end=2026-11-11", admin_pw)

    cohorts = {row["date"]: row for row in data["cohorts"]}
    assert cohorts["2026-10-01"] == {
        "date": "2026-10-01", "members": 15, "d1": 5, "d7": 2, "d30": 1,
        "groups": {"active": 10, "guest": 5, "other": 0},
    }
    assert (cohorts["2026-11-10"]["d1"], cohorts["2026-11-10"]["d7"]) == (2, None)
    assert cohorts["2026-11-11"]["d1"] is None
    active = next(row for row in data["summary"] if row["group"] == "active")
    assert active["d1"] == {"members": 13, "retained": 6}
    assert active["d7"] == {"members": 10, "retained": 2}
    assert data["active_windows"] == {"end": "2026-11-11", "dau": 3, "wau": 9, "mau": 20}
    last = data["daily_active"][-1]
    assert last == {"date": "2026-11-11", "active": 2, "guest": 1, "other": 0, "total": 3}
    assert len(data["daily_active"]) == 42

    sql, params = db.statements[0]
    assert "h.sender_type = 'user'" in sql and "JOIN chatting_room r" in sql
    # MAU needs 30 days of activity before the end date even for a short range;
    # D30 needs activity up to end + 30 days.
    assert params["activity_start_ts"] == datetime(2026, 9, 30, 15, tzinfo=timezone.utc)
    assert params["activity_end_ts"] == datetime(2026, 12, 11, 15, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_usage_reports_length_buckets_and_unmeasured_calls(admin_pw):
    db = ReportingDb([
        ("percentile_cont", [{
            "calls": 10, "callers": 4, "in_progress": 1, "missing_end": 1, "invalid_end": 0,
            "measured": 8, "median_seconds": 150.0, "p90_seconds": 700.26, "avg_seconds": 240.04,
            "total_seconds": 1920.0, "measured_callers": 4, "billed_calls": 2, "billed_minutes": 9,
        }]),
        ("per_member AS", [{"bucket": 0, "members": 2}, {"bucket": 3, "members": 2}]),
        ("FROM calls WHERE seconds IS NOT NULL", [{"bucket": 1, "calls": 5}, {"bucket": 5, "calls": 3}]),
    ])
    data = await _get(db, "/api/v1/admin/dashboard/usage?start=2026-11-01&end=2026-11-11", admin_pw)

    summary = data["summary"]
    assert summary["calls_per_caller"] == 2.5
    assert summary["minutes_per_caller"] == 8.0
    assert summary["p90_seconds"] == 700.3
    assert (summary["in_progress"], summary["missing_end"]) == (1, 1)
    assert "measured_callers" not in summary
    assert [b["calls"] for b in data["duration_buckets"]] == [0, 5, 0, 0, 0, 3]
    assert data["duration_buckets"][-1]["label"] == "20분 이상"
    assert [b["members"] for b in data["calls_per_caller_buckets"]] == [2, 0, 0, 2, 0]
    duration_sql = next(sql for sql, _ in db.statements if "FROM calls WHERE seconds" in sql)
    assert "WHEN seconds < 60 THEN 0" in duration_sql and "ELSE 5 END" in duration_sql
    count_sql = next(sql for sql, _ in db.statements if "per_member AS" in sql)
    assert "WHEN n <= 1 THEN 0" in count_sql and "ELSE 4 END" in count_sql


@pytest.mark.asyncio
async def test_content_names_characters_and_marks_stopped_stages(admin_pw):
    db = ReportingDb([
        ('LEFT JOIN "character" ch', [
            {"character_id": 7, "name": "하린", "calls": 12, "callers": 5, "cleared_calls": 4,
             "avg_seconds": 201.56, "billed_minutes": 0, "messages": 30, "chatters": 3,
             "passes": 3, "fails": 2},
            {"character_id": 9, "name": None, "calls": 0, "callers": 0, "cleared_calls": 0,
             "avg_seconds": None, "billed_minutes": 0, "messages": 4, "chatters": 1,
             "passes": 0, "fails": 0},
        ]),
        ("last_stage AS", [
            {"character_id": 7, "mission_stage": 1, "members": 5, "calls": 7, "cleared_members": 3, "stopped_members": 2},
            {"character_id": 7, "mission_stage": 2, "members": 3, "calls": 5, "cleared_members": 1, "stopped_members": 2},
        ]),
    ])
    data = await _get(db, "/api/v1/admin/dashboard/content?start=2026-11-01&end=2026-11-11", admin_pw)

    assert data["characters"][0]["name"] == "하린"
    assert data["characters"][0]["avg_seconds"] == 201.6
    assert data["characters"][1]["avg_seconds"] is None
    assert data["stages"] == [{
        "character_id": 7, "name": "하린",
        "stages": [
            {"stage": 1, "members": 5, "calls": 7, "cleared_members": 3, "stopped_members": 2},
            {"stage": 2, "members": 3, "calls": 5, "cleared_members": 1, "stopped_members": 2},
        ],
    }]
    chat_sql = db.statements[0][0]
    assert "h.video_chatting_id IS NULL" in chat_sql


@pytest.mark.asyncio
async def test_engagement_rejects_reversed_range(admin_pw):
    db = ReportingDb([])

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            for path in ("retention", "usage", "content"):
                response = await client.get(
                    f"/api/v1/admin/dashboard/{path}?start=2026-11-05&end=2026-11-01", headers=auth
                )
                assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    assert db.statements == []

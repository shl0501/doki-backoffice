from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.dashboard_main import app
from app.db.chat_reporting import get_chat_reporting_db
from app.config import get_settings
from app.services.dashboard_cache import dashboard_cache


class Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class ChatDb:
    def __init__(self):
        self.statements = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.statements.append((sql, params))
        if "FROM runtime.chapter_runs" in sql and "started_at >=" in sql:
            return Result([
                {"run_id": "run-b", "started_at": datetime(2026, 10, 27, tzinfo=timezone.utc)},
                {"run_id": "run-a", "started_at": datetime(2026, 10, 26, tzinfo=timezone.utc)},
            ])
        if "FROM runtime.chapter_runs" in sql:
            return Result([{"run_id": params["run_id"], "opening_dialogue": "안녕"}]
                if params["user_id"] == "2506" else [])
        if "FROM runtime.dialogue_turns" in sql:
            return Result([
                {"turn_no": 1, "user_message": "hi", "character_dialogue": "hello"},
                {"turn_no": 2, "user_message": "bye", "character_dialogue": "see you"},
            ])
        return Result([])


@pytest.mark.asyncio
async def test_call_transcripts_are_admin_only_member_scoped_and_paged(admin_pw):
    db = ChatDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_chat_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            base = "/api/v1/admin/dashboard/members/2506/call-runs"
            assert (await client.get(base)).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            first = await client.get(base + "?start=2026-10-23&end=2026-10-28&limit=1", headers=auth)
            assert first.status_code == 200
            assert first.json()["next_before_run_id"] == "run-b"
            assert (await client.get(base + "?before_run_id=run-b", headers=auth)).status_code == 422
            turns = await client.get(base + "/run-b/turns?limit=1", headers=auth)
            assert turns.status_code == 200
            assert turns.json()["items"][0]["user_message"] == "hi"
            assert turns.json()["next_after_turn_no"] == 1
            assert (await client.get("/api/v1/admin/dashboard/members/999/call-runs/run-b/turns", headers=auth)).status_code == 404
    finally:
        app.dependency_overrides.pop(get_chat_reporting_db, None)

    list_sql, list_params = next((sql, p) for sql, p in db.statements if "started_at >=" in sql)
    assert "user_id = :user_id" in list_sql and "LIMIT :limit" in list_sql
    assert list_params["user_id"] == "2506"
    turn_sql, turn_params = next((sql, p) for sql, p in db.statements if "FROM runtime.dialogue_turns" in sql)
    assert "run_id = :run_id AND turn_no > :after_turn_no" in turn_sql
    assert turn_params["limit"] == 2


@pytest.mark.asyncio
async def test_call_transcript_repeat_uses_server_cache(monkeypatch, admin_pw):
    db = ChatDb()

    async def override_db():
        yield db

    monkeypatch.setattr(get_settings(), "debug", False)
    dashboard_cache.clear()
    app.dependency_overrides[get_chat_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            runs = "/api/v1/admin/dashboard/members/2506/call-runs?start=2026-10-23&end=2026-10-28"
            turns = "/api/v1/admin/dashboard/members/2506/call-runs/run-b/turns"
            assert (await client.get(runs, headers=auth)).status_code == 200
            assert (await client.get(runs, headers=auth)).status_code == 200
            assert (await client.get(turns, headers=auth)).status_code == 200
            assert (await client.get(turns, headers=auth)).status_code == 200
            assert len(db.statements) == 3
    finally:
        dashboard_cache.clear()
        app.dependency_overrides.pop(get_chat_reporting_db, None)

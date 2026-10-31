from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.dashboard_main import app
from app.db.reporting import get_reporting_db
from app.api.routes import dashboard_detail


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
        if "WITH recent AS MATERIALIZED" in sql:
            return Result([
                {"id": 30, "created_at": datetime(2026, 10, 24, 1, tzinfo=timezone.utc)},
                {"id": 29, "created_at": datetime(2026, 10, 24, 0, tzinfo=timezone.utc)},
                {"id": 28, "created_at": datetime(2026, 10, 23, 23, tzinfo=timezone.utc)},
            ])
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
            assert (await client.get(
                "/api/v1/admin/dashboard/members/42/events/payments?start=2026-10-23&end=2026-10-24",
                headers=auth,
            )).status_code == 200
            assert (await client.get("/api/v1/admin/dashboard/members/42/events/unknown", headers=auth)).status_code == 404
            assert (await client.get("/api/v1/admin/dashboard/members/42/events/credits?limit=101", headers=auth)).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = next((sql, params) for sql, params in db.statements if "FROM credit_history" in sql)
    assert "party_id = :member_id" in sql
    payment_sql = next(sql for sql, _ in db.statements if "FROM payment" in sql)
    assert "party_id = :member_id" in payment_sql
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


@pytest.mark.asyncio
async def test_messages_use_bounded_room_reads_and_timestamp_cursor(admin_pw):
    db = ReadOnlyDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            url = "/api/v1/admin/dashboard/members/42/events/messages?start=2026-10-23&end=2026-10-24&limit=2"
            first = await client.get(url, headers=auth)
            assert first.status_code == 200
            assert first.json()["next_before_id"] == 29
            assert first.json()["next_before_created_at"] == "2026-10-24T00:00:00+00:00"
            assert (await client.get(url + "&before_id=29", headers=auth)).status_code == 422
            second = await client.get(url + "&before_id=29&before_created_at=2026-10-24T00:00:00Z", headers=auth)
            assert second.status_code == 200
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = next((sql, params) for sql, params in reversed(db.statements) if "WITH recent AS MATERIALIZED" in sql)
    assert "CROSS JOIN LATERAL" in sql
    assert "h.chatting_room_id = r.id" in sql
    assert "(h.created_at, h.id) < (:before_created_at, :before_id)" in sql
    assert "FROM recent JOIN chatting_history h ON h.id = recent.id" in sql
    assert params["limit"] == 3


@pytest.mark.asyncio
async def test_member_filters_require_real_text_in_selected_window(admin_pw):
    db = ReadOnlyDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            response = await client.get(
                "/api/v1/admin/dashboard/members?status=guest&has_messages=true&start=2026-10-23&end=2026-10-24",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert response.status_code == 200
            assert (await client.get("/api/v1/admin/dashboard/members?status=other", headers={"Authorization": f"Bearer {token}"})).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)

    sql, params = next((sql, params) for sql, params in db.statements if "FROM member m LEFT JOIN user_credit" in sql)
    assert "m.status = :status" in sql
    assert "EXISTS" in sql and "h.message_type = 'text'" in sql
    assert params["status"] == "guest"
    assert params["start_ts"] == datetime(2026, 10, 22, 15, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_feedback_author_filter_stays_within_selected_window(admin_pw):
    db = ReadOnlyDb()

    async def override_db():
        yield db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            response = await client.get(
                "/api/v1/admin/dashboard/members?has_feedback=true&start=2026-10-23&end=2026-10-24",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert response.status_code == 200
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    sql, params = next((sql, params) for sql, params in db.statements if "FROM member m LEFT JOIN user_credit" in sql)
    assert "FROM member_feedback f" in sql and "f.member_id = m.id" in sql
    assert params["end_ts"] == datetime(2026, 10, 24, 15, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_translation_only_accepts_member_owned_message_ids(admin_pw, monkeypatch):
    class TranslationDb(ReadOnlyDb):
        async def execute(self, statement, params):
            self.statements.append((str(statement), params))
            if "FROM chatting_history h" in str(statement):
                return Result([{"id": 10, "content": "Hello"}])
            return Result([])

    db = TranslationDb()

    async def override_db():
        yield db

    monkeypatch.setattr(dashboard_detail, "_translate", lambda value: {"text": "안녕하세요", "source_language": "en"})
    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            path = "/api/v1/admin/dashboard/members/42/translate"
            assert (await client.post(path, json={"message_ids": [10]})).status_code == 401
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            response = await client.post(path, headers=auth, json={"message_ids": [10]})
            assert response.json() == {"items": [{"id": 10, "text": "안녕하세요", "source_language": "en"}]}
            assert (await client.post(path, headers=auth, json={"message_ids": [10, 11]})).status_code == 404
            assert (await client.post(path, headers=auth, json={"message_ids": [10, 10]})).status_code == 422
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    sql, params = next((sql, params) for sql, params in db.statements if "FROM chatting_history h" in sql)
    assert "r.member_id = :member_id" in sql
    assert params["member_id"] == 42


@pytest.mark.asyncio
async def test_feedback_detail_and_translation_are_scoped_to_member(admin_pw, monkeypatch):
    class FeedbackDb(ReadOnlyDb):
        async def execute(self, statement, params):
            sql = str(statement)
            self.statements.append((sql, params))
            if "SELECT id, comment FROM member_feedback" in sql:
                return Result([{"id": 7, "comment": "Great app"}] if params["member_id"] == 42 else [])
            if "FROM member_feedback f" in sql:
                return Result([{"id": 7, "comment": "Great app", "rating": 5, "granted": 50,
                                "reward_credit_id": 90, "reward_credit_amount": 50}])
            return Result([])

    db = FeedbackDb()

    async def override_db():
        yield db

    monkeypatch.setattr(dashboard_detail, "_translate", lambda value: {"text": "좋은 앱", "source_language": "en"})
    app.dependency_overrides[get_reporting_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
            token = (await client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            base = "/api/v1/admin/dashboard/members/42"
            detail = await client.get(base + "/events/feedback", headers=auth)
            assert detail.json()["items"][0]["reward_credit_id"] == 90
            translation = await client.post(base + "/translate-feedback", headers=auth, json={"feedback_id": 7})
            assert translation.json()["text"] == "좋은 앱"
            assert (await client.post("/api/v1/admin/dashboard/members/43/translate-feedback", headers=auth,
                                      json={"feedback_id": 7})).status_code == 404
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    assert any("h.reference_type = 'member_feedback'" in sql for sql, _ in db.statements)

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.reporting import get_reporting_db
from app.dashboard_main import app
from app.api.routes.dashboard import _paid_amount


@pytest.fixture
async def dashboard_client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        yield client


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _ReportingDb:
    def __init__(self):
        self.bounds = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.bounds.append((params["start_ts"], params["end_ts"]))
        day = date(2026, 10, 23)
        if "FROM member_stage_settlement" in sql:
            return _Rows([{"day": day, "passes": 1, "fails": 1}])
        if "FROM member_feedback" in sql:
            return _Rows([{"day": day, "feedback": 1}])
        if "FROM member" in sql:
            return _Rows([{"day": day, "active": 14, "guest": 4, "other": 0}])
        if "FROM video_chatting" in sql:
            return _Rows([{"day": day, "calls": 2, "cleared": 1}])
        if "FROM chatting_history" in sql:
            return _Rows([{"day": day, "messages": 12}])
        if "FROM credit_history" in sql:
            return _Rows([{"day": day, "topups": 1, "bonuses": 2, "uses": 3}])
        if "FROM payment" in sql:
            # Play 라이선스 테스트·App Store 샌드박스 결제는 매출·주문에 넣지 않는다.
            assert "coalesce(store_environment, '') NOT IN ('Test', 'Sandbox')" in sql, sql
        if "FROM payment" in sql and "GROUP BY provider, currency" in sql:
            return _Rows([{"provider": "portone", "currency": "KRW", "priced_orders": 1, "amount": Decimal("3900")}])
        if "FROM payment" in sql:
            return _Rows([{"day": day, "orders": 1}])
        raise AssertionError(sql)


async def test_dashboard_requires_admin(dashboard_client):
    response = await dashboard_client.get("/api/v1/admin/dashboard/overview")
    assert response.status_code == 401


async def test_dashboard_page_and_health_are_served(dashboard_client):
    page = await dashboard_client.get("/admin/dashboard")
    assert page.status_code == 200
    assert "운영 대시보드" in page.text
    health = await dashboard_client.get("/health")
    assert health.json() == {"status": "ok"}


async def test_dashboard_uses_kst_window_and_separates_paid_orders(dashboard_client, admin_pw):
    login = await dashboard_client.post("/api/v1/admin/login", json={"password": admin_pw})
    token = login.json()["access_token"]
    reporting_db = _ReportingDb()

    async def override_db():
        yield reporting_db

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        response = await dashboard_client.get(
            "/api/v1/admin/dashboard/overview?start=2026-10-23&end=2026-10-24",
            headers={"Authorization": f"Bearer {token}"},
        )
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    assert response.status_code == 200
    body = response.json()
    assert body["totals"]["active_signups"] == 14
    assert body["totals"]["guest_signups"] == 4
    assert body["totals"]["paid_orders"] == 1
    assert body["totals"]["passes"] == 1
    assert body["totals"]["fails"] == 1
    assert body["paid_amounts"] == [{"currency": "KRW", "orders": 1, "amount": "3900"}]
    assert body["unpriced_paid_orders"] == 0
    assert len(body["daily"]) == 2
    assert body["daily"][1]["paid_orders"] == 0
    assert all(bounds == (
        datetime(2026, 10, 22, 15, tzinfo=timezone.utc),
        datetime(2026, 10, 24, 15, tzinfo=timezone.utc),
    ) for bounds in reporting_db.bounds)


async def test_dashboard_rejects_reversed_dates(dashboard_client, admin_pw):
    login = await dashboard_client.post("/api/v1/admin/login", json={"password": admin_pw})
    token = login.json()["access_token"]
    response = await dashboard_client.get(
        "/api/v1/admin/dashboard/overview?start=2026-10-24&end=2026-10-23",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 422


async def test_paid_order_without_store_amount_is_not_reported_as_zero_revenue(dashboard_client, admin_pw):
    class MixedPaymentsDb(_ReportingDb):
        async def execute(self, statement, params):
            sql = str(statement)
            if "FROM payment" in sql and "GROUP BY 1 ORDER BY 1" in sql and "currency" not in sql and "credit_history" not in sql:
                self.bounds.append((params["start_ts"], params["end_ts"]))
                return _Rows([{"day": date(2026, 10, 23), "orders": 2}])
            if "FROM payment" in sql and "GROUP BY provider, currency" in sql:
                self.bounds.append((params["start_ts"], params["end_ts"]))
                return _Rows([
                    {"provider": "portone", "currency": "KRW", "priced_orders": 1, "amount": Decimal("3900")},
                    {"provider": "google_play", "currency": None, "priced_orders": 0, "amount": None},
                ])
            return await super().execute(statement, params)

    token = (await dashboard_client.post("/api/v1/admin/login", json={"password": admin_pw})).json()["access_token"]

    async def override_db():
        yield MixedPaymentsDb()

    app.dependency_overrides[get_reporting_db] = override_db
    try:
        response = await dashboard_client.get(
            "/api/v1/admin/dashboard/overview?start=2026-10-23&end=2026-10-24",
            headers={"Authorization": f"Bearer {token}"},
        )
    finally:
        app.dependency_overrides.pop(get_reporting_db, None)
    assert response.status_code == 200
    assert response.json()["paid_amounts"] == [{"currency": "KRW", "orders": 1, "amount": "3900"}]
    assert response.json()["unpriced_paid_orders"] == 1


def test_payment_amounts_use_provider_storage_units():
    assert _paid_amount("portone", "USD", Decimal("499")) == Decimal("4.99")
    assert _paid_amount("paypal", "EUR", Decimal("350")) == Decimal("3.50")
    assert _paid_amount("apple", "USD", Decimal("4.99")) == Decimal("4.99")
    assert _paid_amount("google_play", "KRW", Decimal("1000.00")) == Decimal("1000.00")
    assert _paid_amount("google_play", "INR", Decimal("19.00")) == Decimal("19.00")
    assert _paid_amount("google_play", None, None) is None
    assert _paid_amount("unknown", "USD", Decimal("499")) is None

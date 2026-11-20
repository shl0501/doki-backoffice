from datetime import date, datetime, timezone
from threading import Event, Thread

import pytest
from google.api_core.exceptions import BadRequest, Forbidden, NotFound
from google.auth.exceptions import DefaultCredentialsError
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.dashboard_main import app
from app.services import user_journeys as journeys
from app.services.auth import create_admin_token


@pytest.fixture(autouse=True)
def analytics_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "analytics_bigquery_enabled", True)
    monkeypatch.setattr(settings, "analytics_bigquery_location", "asia-northeast3")
    journeys.cache.clear()
    yield settings
    journeys.cache.clear()


def auth():
    return {"Authorization": "Bearer " + create_admin_token()}


async def test_all_data_routes_require_existing_admin_login(monkeypatch):
    def no_query(*args):
        pytest.fail("Unauthenticated request must not query BigQuery")
    monkeypatch.setattr(journeys, "_execute", no_query)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        for path in ("status", "users", "coverage", "funnel", "timeline?user_id=anonymous123"):
            response = await client.get("/api/v1/admin/dashboard/journeys/" + path)
            assert response.status_code == 401
            assert response.headers["cache-control"] == "no-store"
        assert (await client.get("/admin/journeys")).status_code == 200


async def test_disabled_source_is_explicit_and_never_calls_google(monkeypatch, analytics_settings):
    monkeypatch.setattr(analytics_settings, "analytics_bigquery_enabled", False)
    monkeypatch.setattr(journeys, "_execute", lambda *args: pytest.fail("Disabled source queried"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        state = (await client.get("/api/v1/admin/dashboard/journeys/status", headers=auth())).json()
        assert state["configured"] is False
        assert state["member_identity_linked"] is False
        response = await client.get("/api/v1/admin/dashboard/journeys/users", headers=auth())
        assert response.status_code == 503
        assert response.json()["code"] == "not_configured"
        assert (await client.get("/health")).status_code == 200


@pytest.mark.parametrize("params", [
    {"start": "2024-01-02", "end": "2024-01-01"},
    {"start": "2024-01-01", "end": "2024-01-08"},
    {"end": "2099-01-01"},
    {"app_version": "' OR TRUE --"},
    {"segment": "invalid"},
    {"dropoff_stage": "invalid"},
    {"account_id": "1 OR TRUE"},
    {"account_id": "0"},
])
async def test_rejects_unbounded_or_invalid_queries_before_google(params, monkeypatch):
    monkeypatch.setattr(journeys, "_execute", lambda *args: pytest.fail("Invalid query reached Google"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        response = await client.get("/api/v1/admin/dashboard/journeys/users", params=params, headers=auth())
        assert response.status_code == 422


def test_kst_window_partition_pruning_and_parameterized_user(monkeypatch):
    captured = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: captured.append((sql, params, limit)) or [])
    journeys.timeline(date(2024, 1, 1), date(2024, 1, 1), "1.0.85", "anon-test-123")
    sql, params, limit = captured[0]
    values = {p.name: p.value for p in params if hasattr(p, "value")}
    assert values["start_ts"].astimezone(timezone.utc) == datetime(2023, 12, 31, 15, tzinfo=timezone.utc)
    assert values["end_ts"].astimezone(timezone.utc) == datetime(2024, 1, 1, 15, tzinfo=timezone.utc)
    assert values["partition_start"] == "20231231"
    assert values["partition_end"] == "20240102"
    assert "_TABLE_SUFFIX BETWEEN @partition_start AND @partition_end" in sql
    assert "anon-test-123" not in sql and values["user_id"] == "anon-test-123"
    assert "app_info.version = @app_version" in sql
    assert "platform = 'ANDROID'" in sql
    assert "app_info.id = 'com.dokilabs.android'" in sql
    assert "value.string_value" in sql and "event_params AS" not in sql
    assert "key = 'content'" not in sql and "key = 'email'" not in sql
    assert "ORDER BY event_timestamp, event_bundle_sequence_id, batch_event_index, event_index" in sql
    assert limit == 501


def test_invalid_dataset_cannot_be_interpolated(monkeypatch, analytics_settings):
    monkeypatch.setattr(analytics_settings, "analytics_bigquery_dataset", "analytics_1`; SELECT * FROM other --")
    with pytest.raises(journeys.AnalyticsUnavailable) as error:
        journeys.list_users(date(2024, 1, 1), date(2024, 1, 1), "1.0.85")
    assert error.value.code == "invalid_config"


async def test_authenticated_timeline_is_cached_bounded_and_db_independent(monkeypatch):
    calls = []
    def execute(sql, params, limit):
        calls.append(sql)
        return [{"event_name": "ui_click", "event_index": i, "button_id": "video_call"} for i in range(501)]
    monkeypatch.setattr(journeys, "_execute", execute)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        params = {"user_id": "anon-test-123", "start": "2024-01-01", "end": "2024-01-01"}
        url = "/api/v1/admin/dashboard/journeys/timeline"
        first = await client.get(url, params=params, headers=auth())
        second = await client.get(url, params=params, headers=auth())
        assert first.status_code == second.status_code == 200
        assert len(first.json()["items"]) == 500
        assert first.json()["truncated"] is True
        assert first.json()["cached"] is False and second.json()["cached"] is True
        assert len(calls) == 1
        assert first.headers["cache-control"] == "no-store"
        params["user_id"] = "different-install"
        assert (await client.get(url, params=params, headers=auth())).status_code == 200
        assert len(calls) == 2


def test_users_list_keeps_automatic_only_visitors_and_filters_before_limit(monkeypatch):
    captured = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: captured.append(sql) or [{"user_pseudo_id": str(i)} for i in range(51)])
    result = journeys.list_users(date(2024, 1, 1), date(2024, 1, 7), "1.0.85")
    assert result["truncated"] is True and len(result["items"]) == 50
    assert "HAVING COUNTIF(analytics_schema" not in captured[0]
    assert captured[0].index("WHERE (@segment") < captured[0].index("LIMIT 51")
    assert "ORDER BY last_event_at DESC, user_pseudo_id" in captured[0]


async def test_segment_defaults_to_unconfirmed_and_has_separate_cache(monkeypatch):
    captured = []
    def execute(sql, params, limit):
        values = {p.name: p.value for p in params if hasattr(p, "value")}
        captured.append(values)
        return [{"user_pseudo_id": values["segment"], "country": "South Korea",
                 "app_language": "en", "device_language": "ko-kr"}]
    monkeypatch.setattr(journeys, "_execute", execute)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        url = "/api/v1/admin/dashboard/journeys/users"
        for segment in (None, "all", "no_signup"):
            response = await client.get(url, params={} if segment is None else {"segment": segment}, headers=auth())
            assert response.status_code == 200
            item = response.json()["items"][0]
            assert item["user_pseudo_id"] == (segment or "unconfirmed")
            assert (item["country"], item["app_language"], item["device_language"]) == ("South Korea", "en", "ko-kr")
        assert [values["segment"] for values in captured] == ["unconfirmed", "all", "no_signup"]
        assert all(values["app_version"] == "all" for values in captured)


def test_account_lookup_filters_installations_not_events_and_keeps_separate_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: calls.append((sql, params, limit)) or [])
    for account_id in ("123", "456", "123"):
        journeys.list_users(date(2024, 1, 1), date(2024, 1, 1), "all", "all", "all", account_id)
    assert len(calls) == 2
    sql, params, limit = calls[0]
    assert "123" not in sql
    assert next(p.value for p in params if p.name == "account_id") == "123"
    assert sql.index("FROM classified") < sql.index("@account_id IN UNNEST(backend_account_ids)") < sql.index("LIMIT 51")
    assert limit == 51


async def test_coverage_is_bounded_cached_and_distinct_from_first_open_funnel(monkeypatch):
    calls = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: calls.append((sql, params, limit)) or [{"installations": 80}])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        url = "/api/v1/admin/dashboard/journeys/coverage"
        first = await client.get(url, headers=auth())
        second = await client.get(url, headers=auth())
    assert first.status_code == second.status_code == 200
    assert first.json()["items"][0]["installations"] == 80
    assert second.json()["cached"] is True and len(calls) == 1
    assert "e.event_timestamp >= f.first_open_at" not in calls[0][0]
    assert "LIMIT 51" not in calls[0][0]
    assert calls[0][2] == 2


def test_duplicate_inflight_queries_are_rejected_and_release_slot_on_error(monkeypatch):
    entered, release = Event(), Event()
    errors = []
    def execute(*args):
        entered.set()
        release.wait(3)
        raise journeys.AnalyticsUnavailable("source_unavailable", "test")
    def run():
        try:
            journeys.list_users(date(2024, 1, 1), date(2024, 1, 1), "1.0.85")
        except journeys.AnalyticsUnavailable as error:
            errors.append(error.code)
    monkeypatch.setattr(journeys, "_execute", execute)
    thread = Thread(target=run)
    thread.start()
    try:
        assert entered.wait(2)
        with pytest.raises(journeys.AnalyticsUnavailable) as error:
            journeys.list_users(date(2024, 1, 1), date(2024, 1, 1), "1.0.85")
        assert error.value.status == 429
    finally:
        release.set()
        thread.join(3)
    assert errors == ["source_unavailable"]
    assert not journeys._active


def test_google_query_has_cost_timeout_and_result_limits(monkeypatch, analytics_settings):
    seen = {}
    class Job:
        def result(self, **kwargs):
            seen["result"] = kwargs
            return [{"event_name": "ui_click"}]
    class Client:
        def __init__(self, **kwargs): seen["client"] = kwargs
        def query(self, sql, **kwargs):
            seen["query"] = kwargs
            return Job()
        def close(self): seen["closed"] = True
    monkeypatch.setattr(journeys.bigquery, "Client", Client)
    assert journeys._execute("SELECT 1", [], 501) == [{"event_name": "ui_click"}]
    config = seen["query"]["job_config"]
    assert config.maximum_bytes_billed == analytics_settings.analytics_bigquery_max_bytes
    assert int(config.job_timeout_ms) == 10000
    assert config.use_legacy_sql is False and config.use_query_cache is True
    assert seen["query"]["retry"] is None and seen["query"]["job_retry"] is None
    assert seen["result"]["timeout"] == 10 and seen["result"]["max_results"] == 501
    assert seen["closed"] is True


@pytest.mark.parametrize("exception,code", [
    (DefaultCredentialsError("private credential path"), "credentials_required"),
    (Forbidden("private project and query"), "access_denied"),
    (Forbidden("bytes billed limit"), "query_budget"),
    (NotFound("private dataset"), "export_pending"),
    (BadRequest("private-project:analytics_123.events_* does not match any table."), "export_pending"),
    (BadRequest("private invalid schema"), "query_failed"),
    (BadRequest("Query exceeded limit for bytes billed"), "query_budget"),
])
def test_cloud_errors_are_actionable_without_leaking_details(monkeypatch, exception, code):
    def client(**kwargs): raise exception
    monkeypatch.setattr(journeys.bigquery, "Client", client)
    with pytest.raises(journeys.AnalyticsUnavailable) as error:
        journeys._execute("SELECT 1", [], 51)
    assert error.value.code == code
    assert "private" not in error.value.message


def test_timed_out_job_is_cancelled(monkeypatch):
    calls = []
    class Job:
        def result(self, **kwargs): raise TimeoutError()
        def cancel(self, **kwargs): calls.append("cancel")
    class Client:
        def __init__(self, **kwargs): pass
        def query(self, *args, **kwargs): return Job()
        def close(self): calls.append("close")
    monkeypatch.setattr(journeys.bigquery, "Client", Client)
    with pytest.raises(journeys.AnalyticsUnavailable) as error:
        journeys._execute("SELECT 1", [], 51)
    assert error.value.code == "timeout"
    assert calls == ["cancel", "close"]


async def test_journeys_page_uses_existing_alb_member_path():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        response = await client.get("/admin/members?view=journeys")
        assert response.status_code == 200
        assert "사용자 행동" in response.text
        assert "/api/v1/admin/dashboard/journeys/" in response.text


def test_deployment_gate_checks_dataset_access_without_event_rows(monkeypatch):
    seen = []
    monkeypatch.setattr(journeys, "_execute", lambda *args: seen.append(args) or [])
    journeys.check_connection()
    assert "example-gcp-project.analytics_551192403.INFORMATION_SCHEMA.TABLES" in seen[0][0]
    assert seen[0][1:] == ([], 1)


async def test_funnel_uses_all_first_opens_and_cached_aggregate(monkeypatch):
    calls = []
    def execute(sql, params, limit):
        calls.append((sql, params, limit))
        return [{"first_open_visitors": 100, "signup_visitors": 20, "unconverted_visitors": 80}]
    monkeypatch.setattr(journeys, "_execute", execute)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        url = "/api/v1/admin/dashboard/journeys/funnel"
        first = await client.get(url, headers=auth())
        second = await client.get(url, headers=auth())
        assert first.status_code == second.status_code == 200
        assert first.json()["items"][0]["first_open_visitors"] == 100
        assert second.json()["cached"] is True
        assert first.headers["cache-control"] == "no-store"
    assert len(calls) == 1 and calls[0][2] == 2
    assert "e.event_timestamp >= f.first_open_at" in calls[0][0]
    assert "LIMIT 51" not in calls[0][0]


def test_stage_drilldown_has_own_cache_and_first_open_population(monkeypatch):
    calls = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: calls.append((sql, params)) or [])
    for stage in ("all", "auth", "all"):
        journeys.list_users(date(2024, 1, 1), date(2024, 1, 1), "1.0.85", "no_signup", stage)
    assert len(calls) == 2
    assert "e.event_timestamp >= f.first_open_at" not in calls[0][0]
    assert "e.event_timestamp >= f.first_open_at" in calls[1][0]
    assert next(p.value for p in calls[1][1] if p.name == "dropoff_stage") == "auth"

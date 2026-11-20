"""Opt-in SQL regression using only synthetic constants, never export tables.

Run with DOKI_VERIFY_BQ_SQL=1 and an already authorized Google ADC identity.
"""
import json
import os
from datetime import date

import google.auth
import pytest
from fastapi.encoders import jsonable_encoder
from google.cloud import bigquery

from app.config import get_settings
from app.services import user_journeys as journeys


SYNTHETIC_SOURCE = """WITH synthetic_source AS (
      SELECT '20261119' AS _TABLE_SUFFIX, JSON_VALUE(row, '$.id') AS user_pseudo_id,
        UNIX_MICROS(TIMESTAMP('2026-11-19 01:00:00+09')) + COALESCE(CAST(JSON_VALUE(row, '$.seconds') AS INT64), offset) * 1000000 AS event_timestamp,
        JSON_VALUE(row, '$.event') AS event_name,
        STRUCT('com.dokilabs.android' AS id, COALESCE(JSON_VALUE(row, '$.version'), '1.0.85') AS version) AS app_info,
        STRUCT(JSON_VALUE(row, '$.country') AS country) AS geo,
        STRUCT(JSON_VALUE(row, '$.device_language') AS language) AS device,
        1 AS event_bundle_sequence_id, offset AS batch_event_index, 'ANDROID' AS platform,
        ARRAY(SELECT AS STRUCT JSON_VALUE(param, '$.key') AS key,
          STRUCT(JSON_VALUE(param, '$.string_value') AS string_value,
                 CAST(JSON_VALUE(param, '$.int_value') AS INT64) AS int_value) AS value
          FROM UNNEST(JSON_QUERY_ARRAY(row, '$.params')) AS param) AS event_params
      FROM UNNEST(JSON_QUERY_ARRAY(@synthetic_events)) AS row WITH OFFSET AS offset
    ), """


@pytest.mark.skipif(os.getenv("DOKI_VERIFY_BQ_SQL") != "1", reason="Explicit BigQuery synthetic verification only")
def test_signup_segments_and_country_languages_with_real_sql(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "analytics_bigquery_enabled", True)
    monkeypatch.setattr(settings, "analytics_bigquery_location", "asia-northeast3")
    captured = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: captured.append((sql, params)) or [])
    journeys.cache.clear()
    cases = {
        "no_signup": {"first_only", "failed", "guest"},
        "new_no_signup": {"first_only", "failed"},
        "signup": {"converted"},
        "member": {"returning", "logged_out", "auth_success"},
        "unknown": {"unknown"},
        "all": {"first_only", "failed", "guest", "converted", "returning", "logged_out", "auth_success", "unknown"},
    }
    for segment in cases:
        journeys.list_users(date(2026, 11, 19), date(2026, 11, 19), "1.0.85", segment)
    journeys.timeline(date(2026, 11, 19), date(2026, 11, 19), "1.0.85", "failed")
    rows = []
    def add(identity, name, account=None, **params):
        row = {"id": identity, "event": name, "country": "South Korea", "device_language": "en-us",
               "params": {"app_language": "ko", **params}}
        if account:
            row["params"].update(account_type=account, analytics_schema=1)
        rows.append(row)
    add("first_only", "first_open")
    rows[-1].update(country=None, device_language="ja-jp", params={})
    add("failed", "first_open")
    add("failed", "auth_attempt", "anonymous", screen="login")
    add("failed", "auth_result", "anonymous", screen="login", result="provider_failed", reason="no_credential")
    add("failed", "app_background", "anonymous", last_action="login_google")
    add("guest", "guest_entry", "guest")
    add("converted", "auth_attempt", "anonymous")
    add("converted", "sign_up", "member")
    add("returning", "first_open")
    add("returning", "login", "member")
    add("logged_out", "screen_view", "member")
    add("logged_out", "app_background", "anonymous")
    add("auth_success", "auth_result", result="success")
    add("unknown", "session_start")
    add("wrong_version", "first_open")
    rows[-1]["version"] = "other"
    source = SYNTHETIC_SOURCE
    for row in rows:
        row["params"] = [{"key": key, "int_value" if isinstance(value, int) else "string_value": value}
                         for key, value in row["params"].items()]
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    client = bigquery.Client(project=settings.analytics_bigquery_project, location=settings.analytics_bigquery_location,
                            credentials=credentials.with_quota_project(settings.analytics_bigquery_project))
    try:
        for name, (sql, params) in zip([*cases, "timeline"], captured):
            sql = source + sql.lstrip().removeprefix("WITH ").replace(journeys._table(), "synthetic_source")
            assert ".events_*" not in sql
            config = bigquery.QueryJobConfig(query_parameters=[*params, bigquery.ScalarQueryParameter("synthetic_events", "STRING", json.dumps(rows))],
                                            maximum_bytes_billed=268435456, labels={"surface": "admin-synthetic-verification"})
            job = client.query(sql, job_config=config)
            result = jsonable_encoder([dict(row) for row in job.result(timeout=15)])
            json.dumps(result)
            assert job.total_bytes_processed == 0
            if name == "timeline":
                assert [row["event_name"] for row in result] == ["first_open", "auth_attempt", "auth_result", "app_background"]
                assert result[-1]["country"] == "South Korea"
                assert result[-1]["app_language"] == "ko" and result[-1]["device_language"] == "en-us"
            else:
                assert {row["user_pseudo_id"] for row in result} == cases[name]
                by_id = {row["user_pseudo_id"]: row for row in result}
                if "first_only" in by_id:
                    assert by_id["first_only"]["event_count"] == 1
                    assert by_id["first_only"]["country"] is None
                    assert by_id["first_only"]["app_language"] is None
                    assert by_id["first_only"]["device_language"] == "ja-jp"
                if "failed" in by_id:
                    assert by_id["failed"]["furthest_step"] == 3
                    assert by_id["failed"]["last_interaction"]["event_name"] == "auth_result"
                    assert by_id["failed"]["last_problem"]["result"] == "provider_failed"
    finally:
        client.close()
        journeys.cache.clear()


@pytest.mark.skipif(os.getenv("DOKI_VERIFY_BQ_SQL") != "1", reason="Explicit BigQuery synthetic verification only")
def test_dropoff_totals_drilldown_and_signup_recovery(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "analytics_bigquery_enabled", True)
    monkeypatch.setattr(settings, "analytics_bigquery_location", "asia-northeast3")
    journeys.cache.clear()
    captured = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: captured.append((sql, params)) or [])
    day = date(2026, 11, 19)
    journeys.funnel(day, day, "1.0.85")
    journeys.list_users(day, day, "1.0.85", "new_no_signup", "auth")
    rows = []
    def add(identity, event, *, seconds=None, version="1.0.85", **params):
        rows.append({"id": identity, "event": event, "seconds": seconds, "version": version,
                     "country": "South Korea", "device_language": "en-us",
                     "params": [{"key": key, "int_value" if isinstance(value, int) else "string_value": value}
                                for key, value in params.items()]})
    for i in range(71):
        identity = f"failed_{i:03}"
        add(identity, "first_open")
        add(identity, "auth_attempt", analytics_schema=1, account_type="anonymous", app_language="ko")
        add(identity, "auth_result", analytics_schema=1, account_type="anonymous", result="provider_failed")
    add("launch", "first_open")
    add("launch", "app_foreground", analytics_schema=1, account_type="anonymous")
    add("explore", "first_open")
    add("explore", "character_view", analytics_schema=1, account_type="guest", app_language="ko")
    rows[-1]["country"] = "United States"
    add("login", "first_open")
    add("login", "screen_view", analytics_schema=1, account_type="anonymous", screen="login")
    add("unknown", "first_open")
    add("converted", "first_open")
    add("converted", "auth_result", analytics_schema=1, account_type="anonymous", result="cancelled")
    add("converted", "sign_up", analytics_schema=1, account_type="member")
    add("existing", "first_open")
    add("existing", "login", account_type="member")
    add("before_first", "sign_up", seconds=1, account_type="member")
    add("before_first", "first_open", seconds=2)
    add("no_first_open", "auth_attempt", analytics_schema=1, account_type="anonymous")
    add("wrong_version", "first_open", version="other")
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    client = bigquery.Client(project=settings.analytics_bigquery_project, location=settings.analytics_bigquery_location,
                            credentials=credentials.with_quota_project(settings.analytics_bigquery_project))
    def run(capture, data):
        sql, params = capture
        sql = SYNTHETIC_SOURCE + sql.lstrip().removeprefix("WITH ").replace(journeys._table(), "synthetic_source")
        assert ".events_*" not in sql
        config = bigquery.QueryJobConfig(query_parameters=[*params, bigquery.ScalarQueryParameter("synthetic_events", "STRING", json.dumps(data))],
                                        maximum_bytes_billed=268435456, labels={"surface": "admin-synthetic-verification"})
        job = client.query(sql, job_config=config)
        result = jsonable_encoder([dict(row) for row in job.result(timeout=15)])
        assert job.total_bytes_processed == 0
        return result
    try:
        summary = run(captured[0], rows)[0]
        assert (summary["first_open_visitors"], summary["member_without_signup_visitors"], summary["eligible_visitors"]) == (78, 1, 77)
        assert (summary["signup_visitors"], summary["unconverted_visitors"], summary["instrumented_visitors"]) == (1, 76, 75)
        assert {row["stage"]: row["visitors"] for row in summary["dropoffs"]} == {"auth": 71, "launch": 1, "explore": 1, "login": 1, "unknown": 2}
        assert sum(row["visitors"] for row in summary["problems"]) == 71
        assert next(row["visitors"] for row in summary["dimensions"] if row["dimension"] == "country" and row["value"] == "United States") == 1
        drilldown = run(captured[1], rows)
        assert len(drilldown) == 51
        assert all(row["dropoff_stage"] == "auth" and row["user_pseudo_id"].startswith("failed_") for row in drilldown)
        empty = run(captured[0], [])[0]
        assert empty["eligible_visitors"] == 0 and empty["dropoffs"] == []
    finally:
        client.close()
        journeys.cache.clear()


@pytest.mark.skipif(os.getenv("DOKI_VERIFY_BQ_SQL") != "1", reason="Explicit BigQuery synthetic verification only")
def test_all_versions_account_links_and_unknown_coverage(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "analytics_bigquery_enabled", True)
    monkeypatch.setattr(settings, "analytics_bigquery_location", "asia-northeast3")
    captured = []
    monkeypatch.setattr(journeys, "_execute", lambda sql, params, limit: captured.append((sql, params)) or [])
    journeys.cache.clear()
    day = date(2026, 11, 19)
    journeys.coverage(day, day, "all")
    journeys.list_users(day, day, "all", "unconfirmed")
    journeys.list_users(day, day, "all", "all", "all", "123")
    journeys.timeline(day, day, "all", "upgraded")
    journeys.funnel(day, day, "all")
    journeys.list_users(day, day, "all", "all", "all", "999")
    rows = [
        {"id": "upgraded", "event": "first_open", "version": "1.0.63", "params": []},
        {"id": "upgraded", "event": "account_link", "version": "1.0.86", "params": [
            {"key": "backend_account_id", "string_value": "123"}, {"key": "account_type", "string_value": "guest"}, {"key": "analytics_schema", "int_value": 1}]},
        {"id": "upgraded", "event": "account_link", "version": "1.0.86", "params": [
            {"key": "backend_account_id", "string_value": "456"}, {"key": "account_type", "string_value": "guest"}, {"key": "analytics_schema", "int_value": 1}]},
        {"id": "upgraded", "event": "sign_up", "version": "1.0.86", "params": [
            {"key": "backend_account_id", "string_value": "789"}, {"key": "account_type", "string_value": "member"}]},
        {"id": "old_unknown", "event": "screen_view", "version": "1.0.63", "params": []},
        {"id": "new_guest", "event": "first_open", "version": "1.0.86", "params": []},
    ]
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    client = bigquery.Client(project=settings.analytics_bigquery_project, location=settings.analytics_bigquery_location,
                            credentials=credentials.with_quota_project(settings.analytics_bigquery_project))
    results = []
    try:
        for sql, params in captured:
            sql = SYNTHETIC_SOURCE + sql.lstrip().removeprefix("WITH ").replace(journeys._table(), "synthetic_source")
            assert ".events_*" not in sql
            config = bigquery.QueryJobConfig(query_parameters=[*params, bigquery.ScalarQueryParameter("synthetic_events", "STRING", json.dumps(rows))],
                                            maximum_bytes_billed=268435456, job_timeout_ms=10000)
            job = client.query(sql, job_config=config)
            results.append(jsonable_encoder([dict(row) for row in job.result(timeout=15)]))
            assert job.total_bytes_processed == 0
        coverage, unconfirmed, linked, timeline, funnel, missing = results
        assert coverage[0]["installations"] == 3
        assert (coverage[0]["no_signup"], coverage[0]["unknown"], coverage[0]["signup"], coverage[0]["linked"]) == (1, 1, 1, 1)
        assert {r["user_pseudo_id"] for r in unconfirmed} == {"old_unknown", "new_guest"}
        assert len(linked) == 1 and linked[0]["user_pseudo_id"] == "upgraded"
        assert set(linked[0]["backend_account_ids"]) == {"123", "456", "789"}
        assert set(linked[0]["app_versions"]) == {"1.0.63", "1.0.86"}
        assert [r["event_name"] for r in timeline] == ["first_open", "account_link", "account_link", "sign_up"]
        assert funnel[0]["first_open_visitors"] == 2 and funnel[0]["signup_visitors"] == 1
        assert missing == []
    finally:
        client.close()
        journeys.cache.clear()

"""Bounded, parameterized reads of GA4 daily exports; no application DB access."""

import re
from datetime import date, datetime, time, timedelta, timezone
from threading import Lock
from zoneinfo import ZoneInfo

from google.api_core import exceptions as cloud_errors
from google.auth.exceptions import GoogleAuthError
from google.cloud import bigquery

from app.config import get_settings
from app.services.dashboard_cache import DashboardCache
from app.services.analytics_credentials import analytics_credentials

KST = ZoneInfo("Asia/Seoul")
GA4_URL = "https://analytics.google.com/analytics/web/#/analysis/a368210102p551192403/edit/JzSXSRWwTAKAGPl6DG8xrw"
EVENTS = (
    "first_open", "session_start", "screen_view", "ui_click", "character_view",
    "auth_attempt", "auth_result", "sign_up", "login", "guest_entry",
    "onboarding_check", "profile_setup_result", "consent_result", "onboarding_ready",
    "explore_load_result", "permission_notice_view", "microphone_permission",
    "story_view", "call_entry_blocked", "call_connect_attempt", "call_connect_result",
    "call_start_result", "call_start", "call_turn_submit", "call_turn_result",
    "call_engaged", "call_result", "paywall_view", "checkout_result", "plans_open",
    "app_foreground", "app_background", "account_link",
)
STRING_PARAMS = (
    "journey_id", "screen", "screen_name", "previous_screen", "button_id", "result",
    "reason", "method", "account_type", "app_language", "last_action", "phase",
    "direction", "kind", "character_id", "backend_account_id",
)
NUMBER_PARAMS = (
    "event_index", "ga_session_id", "analytics_schema", "app_build", "home_enabled",
    "elapsed_ms", "position", "stage", "turn_count", "locked", "following",
)
cache = DashboardCache(ttl_seconds=120, max_entries=64)
_active: set[tuple] = set()
_active_lock = Lock()


class AnalyticsUnavailable(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def source_status() -> dict:
    settings = get_settings()
    configured = bool(settings.analytics_bigquery_enabled and settings.analytics_bigquery_location)
    return {
        "configured": configured,
        "source": "ga4_daily_export",
        "identity": "anonymous_app_installation",
        "member_identity_linked": False,
        "account_lookup_supported": True,
        "max_days": 7,
        "cache_seconds": 120,
        "default_app_version": "all",
        "ga4_url": GA4_URL,
        "message": "일별 내보내기 데이터입니다. 오늘 기록과 늦게 전송된 기록은 나중에 반영될 수 있습니다."
        if configured else "행동 데이터 연결을 준비 중입니다. 기존 기록은 GA4에서 확인할 수 있습니다.",
    }


def window(start: date | None, end: date | None) -> tuple[date, date]:
    today = datetime.now(KST).date()
    end = end or today - timedelta(days=1)
    start = start or end
    if end < start or (end - start).days >= 7 or end > today:
        raise AnalyticsUnavailable("invalid_range", "오늘까지의 날짜에서 최대 7일을 선택하세요.", 422)
    return start, end


def _table() -> str:
    settings = get_settings()
    if not source_status()["configured"]:
        raise AnalyticsUnavailable("not_configured", "행동 데이터 연결을 준비 중입니다.")
    project, dataset = settings.analytics_bigquery_project, settings.analytics_bigquery_dataset
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,61}[a-z0-9]", project) or not re.fullmatch(r"analytics_[0-9]+", dataset):
        raise AnalyticsUnavailable("invalid_config", "행동 데이터 연결 설정을 확인해야 합니다.")
    if not re.fullmatch(r"[A-Za-z0-9-]{2,40}", settings.analytics_bigquery_location):
        raise AnalyticsUnavailable("invalid_config", "행동 데이터 저장 위치 설정을 확인해야 합니다.")
    return f"`{project}.{dataset}.events_*`"


def _parameters(start: date, end: date, app_version: str) -> list:
    # Partition dates follow the property's timezone. Pad the partitions, but
    # filter exact KST timestamps. Lexical suffix bounds exclude intraday tables.
    return [
        bigquery.ScalarQueryParameter("partition_start", "STRING", (start - timedelta(days=1)).strftime("%Y%m%d")),
        bigquery.ScalarQueryParameter("partition_end", "STRING", (end + timedelta(days=1)).strftime("%Y%m%d")),
        bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", datetime.combine(start, time.min, KST)),
        bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", datetime.combine(end + timedelta(days=1), time.min, KST)),
        bigquery.ScalarQueryParameter("app_version", "STRING", app_version),
        bigquery.ArrayQueryParameter("events", "STRING", EVENTS),
    ]


def _base() -> str:
    fields = [f"(SELECT COALESCE(value.string_value, CAST(value.int_value AS STRING)) FROM UNNEST(event_params) WHERE key = '{key}' LIMIT 1) AS {key}" for key in STRING_PARAMS]
    fields += [f"(SELECT value.int_value FROM UNNEST(event_params) WHERE key = '{key}' LIMIT 1) AS `{key}`" for key in NUMBER_PARAMS]
    return f"""
        SELECT user_pseudo_id, event_timestamp, event_name, app_info.version AS app_version,
               geo.country AS country, device.language AS device_language,
               event_bundle_sequence_id, batch_event_index,
               {', '.join(fields)}
          FROM {_table()}
         WHERE _TABLE_SUFFIX BETWEEN @partition_start AND @partition_end
           AND event_timestamp >= UNIX_MICROS(@start_ts)
           AND event_timestamp < UNIX_MICROS(@end_ts)
           AND platform = 'ANDROID' AND app_info.id = 'com.dokilabs.android'
           AND (@app_version = 'all' OR app_info.version = @app_version)
           AND user_pseudo_id IS NOT NULL
           AND event_name IN UNNEST(@events)
    """


def _execute(sql: str, params: list, row_limit: int) -> list[dict]:
    settings = get_settings()
    job = None
    client = None
    try:
        client = bigquery.Client(project=settings.analytics_bigquery_project, location=settings.analytics_bigquery_location,
                                 credentials=analytics_credentials())
        config = bigquery.QueryJobConfig(
            use_legacy_sql=False, use_query_cache=True, query_parameters=params,
            maximum_bytes_billed=settings.analytics_bigquery_max_bytes,
            job_timeout_ms=10000, labels={"surface": "admin-user-journeys"},
        )
        job = client.query(sql, job_config=config, timeout=5, retry=None, job_retry=None)
        return [dict(row) for row in job.result(timeout=10, max_results=row_limit, retry=None, job_retry=None)]
    except cloud_errors.NotFound:
        raise AnalyticsUnavailable("export_pending", "행동 데이터가 아직 도착하지 않았습니다. 내보내기 연결과 첫 일별 데이터 생성을 확인하세요.") from None
    except GoogleAuthError:
        raise AnalyticsUnavailable("credentials_required", "행동 데이터를 읽는 서버 인증 설정이 필요합니다.") from None
    except (cloud_errors.Forbidden, cloud_errors.Unauthorized) as error:
        if any(item.get("reason") in ("billingTierLimitExceeded", "quotaExceeded") for item in (error.errors or [])) or "bytes billed" in str(error).lower():
            raise AnalyticsUnavailable("query_budget", "조회 용량 한도를 넘었습니다. 날짜 범위를 줄여 다시 조회하세요.", 422) from None
        raise AnalyticsUnavailable("access_denied", "행동 데이터 조회 권한을 확인해야 합니다.") from None
    except cloud_errors.BadRequest as error:
        # An empty wildcard export is HTTP 400, unlike a missing dataset (404).
        if "events_* does not match any table" in str(error).lower():
            raise AnalyticsUnavailable("export_pending", "첫 일별 행동 데이터 생성을 기다리고 있습니다. 데이터가 도착한 뒤 다시 조회하세요.") from None
        budget = any(item.get("reason") in ("billingTierLimitExceeded", "quotaExceeded") for item in (error.errors or [])) or "bytes billed" in str(error).lower()
        if budget:
            raise AnalyticsUnavailable("query_budget", "조회 용량 한도를 넘었습니다. 날짜 범위를 줄여 다시 조회하세요.", 422) from None
        raise AnalyticsUnavailable("query_failed", "행동 데이터 형식과 연결 설정을 확인해야 합니다.") from None
    except (TimeoutError, cloud_errors.DeadlineExceeded):
        if job is not None:
            try:
                job.cancel(timeout=2, retry=None)
            except Exception:
                pass
        raise AnalyticsUnavailable("timeout", "조회 시간이 초과됐습니다. 날짜 범위를 줄여 다시 시도하세요.", 504) from None
    except cloud_errors.GoogleAPICallError:
        raise AnalyticsUnavailable("source_unavailable", "행동 데이터 서비스를 잠시 사용할 수 없습니다.") from None
    finally:
        if client is not None:
            client.close()


def _fetch(key: tuple, sql: str, params: list, limit: int) -> dict:
    settings = get_settings()
    key = (settings.analytics_bigquery_project, settings.analytics_bigquery_dataset, settings.analytics_bigquery_location, *key)
    with _active_lock:
        cached = cache.get(key)
        if cached is not None:
            return {**cached, "cached": True}
        if key in _active or len(_active) >= 2:
            raise AnalyticsUnavailable("busy", "다른 행동 기록을 조회 중입니다. 잠시 후 다시 시도하세요.", 429)
        _active.add(key)
    generation = cache.generation()
    try:
        rows = _execute(sql, params, limit + 1)
        result = {"items": rows[:limit], "truncated": len(rows) > limit,
                  "fetched_at": datetime.now(timezone.utc).isoformat(), "cached": False,
                  "source": "ga4_daily_export", "limit": limit}
        cache.put(key, result, generation)
        return result
    finally:
        with _active_lock:
            _active.discard(key)


def _classified(first_open_only: bool = False) -> str:
    # The cohort includes only events at/after this window's first_open.
    # Shared by aggregates and drill-down so their populations cannot diverge.
    cohort = """, first_opens AS (
        SELECT user_pseudo_id, MIN(event_timestamp) AS first_open_at
          FROM raw_events WHERE event_name = 'first_open' GROUP BY user_pseudo_id
    ), events AS (
        SELECT e.* FROM raw_events e JOIN first_opens f USING (user_pseudo_id)
         WHERE e.event_timestamp >= f.first_open_at
    )""" if first_open_only else ", events AS (SELECT * FROM raw_events)"
    return f"""
        WITH raw_events AS ({_base()}) {cohort}, installations AS (
        SELECT user_pseudo_id, MIN(event_timestamp) AS first_event_at,
               ARRAY_AGG(DISTINCT app_version IGNORE NULLS) AS app_versions,
               ARRAY_AGG(DISTINCT backend_account_id IGNORE NULLS) AS backend_account_ids,
               MAX(event_timestamp) AS last_event_at, COUNT(*) AS event_count,
               COUNTIF(event_name = 'ui_click') AS click_count,
               COUNTIF(analytics_schema = 1) AS instrumented_event_count,
               COUNTIF(event_name = 'first_open') > 0 AS first_open_seen,
               COUNTIF(event_name = 'sign_up') > 0 AS signup_seen,
               COUNTIF(account_type = 'member' OR event_name = 'login'
                       OR (event_name = 'auth_result' AND result = 'success')) > 0 AS member_seen,
               COUNTIF(account_type IN ('anonymous', 'guest')) > 0 AS pre_signup_seen,
               MAX(CASE WHEN event_name = 'onboarding_ready' THEN 7
                        WHEN screen = 'terms_consent' OR event_name = 'consent_result' THEN 6
                        WHEN screen = 'profile_setup' OR event_name = 'profile_setup_result' THEN 5
                        WHEN event_name = 'sign_up' THEN 4
                        WHEN event_name IN ('auth_attempt', 'auth_result') OR button_id IN ('login_google', 'login_kakao') THEN 3
                        WHEN screen = 'login' OR button_id = 'login_entry' THEN 2
                        WHEN event_name IN ('guest_entry', 'character_view', 'ui_click')
                             OR screen IN ('explore', 'home') THEN 1 ELSE 0 END) AS furthest_step,
               ARRAY_AGG(NULLIF(country, '') IGNORE NULLS ORDER BY event_timestamp DESC LIMIT 1)[SAFE_OFFSET(0)] AS country,
               ARRAY_AGG(NULLIF(device_language, '') IGNORE NULLS ORDER BY event_timestamp DESC LIMIT 1)[SAFE_OFFSET(0)] AS device_language,
               ARRAY_AGG(NULLIF(app_language, '') IGNORE NULLS ORDER BY event_timestamp DESC LIMIT 1)[SAFE_OFFSET(0)] AS app_language,
               ARRAY_AGG(IF(event_name NOT IN ('session_start', 'app_foreground', 'app_background'),
                            STRUCT(screen, button_id, last_action, account_type, event_name, result), NULL)
                         IGNORE NULLS ORDER BY event_timestamp DESC, event_index DESC LIMIT 1)[SAFE_OFFSET(0)] AS last_interaction,
               ARRAY_AGG(IF(REGEXP_CONTAINS(COALESCE(result, ''), r'failed|cancelled|denied|exception|^fail$')
                            OR event_name = 'call_entry_blocked', STRUCT(event_name, result, reason), NULL)
                         IGNORE NULLS ORDER BY event_timestamp DESC, event_index DESC LIMIT 1)[SAFE_OFFSET(0)] AS last_problem,
               ARRAY_AGG(STRUCT(screen, button_id, last_action, account_type, event_name, result)
                         ORDER BY event_timestamp DESC, event_index DESC LIMIT 1)[OFFSET(0)] AS last_event
          FROM events
         GROUP BY user_pseudo_id
        ), statuses AS (
          SELECT *, CASE WHEN signup_seen THEN 'signup'
                         WHEN member_seen THEN 'member'
                         WHEN first_open_seen OR pre_signup_seen THEN 'no_signup'
                         ELSE 'unknown' END AS signup_status
            FROM installations
        )
        , classified AS (
          SELECT *, CASE WHEN signup_status != 'no_signup' THEN NULL
                         WHEN instrumented_event_count = 0 THEN 'unknown'
                         WHEN furthest_step >= 3 THEN 'auth'
                         WHEN furthest_step = 2 THEN 'login'
                         WHEN furthest_step = 1 THEN 'explore'
                         ELSE 'launch' END AS dropoff_stage
            FROM statuses
        )
    """


def list_users(start: date, end: date, app_version: str, segment: str = "no_signup",
               dropoff_stage: str = "all", account_id: str | None = None) -> dict:
    cohort = segment == "new_no_signup" or dropoff_stage != "all"
    sql = _classified(cohort) + """
        SELECT * FROM classified
         WHERE (@segment = 'all' OR signup_status = @segment
            OR (@segment = 'unconfirmed' AND signup_status IN ('no_signup', 'unknown'))
            OR (@segment = 'new_no_signup' AND signup_status = 'no_signup' AND first_open_seen))
           AND (@dropoff_stage = 'all' OR dropoff_stage = @dropoff_stage)
           AND (@account_id IS NULL OR @account_id IN UNNEST(backend_account_ids))
         ORDER BY last_event_at DESC, user_pseudo_id
         LIMIT 51
    """
    params = _parameters(start, end, app_version) + [bigquery.ScalarQueryParameter("segment", "STRING", segment),
                                                   bigquery.ScalarQueryParameter("dropoff_stage", "STRING", dropoff_stage),
                                                   bigquery.ScalarQueryParameter("account_id", "STRING", account_id)]
    return _fetch(("users", str(start), str(end), app_version, segment, dropoff_stage, account_id), sql, params, 50)


def coverage(start: date, end: date, app_version: str) -> dict:
    """All observed installations, separate from the first-open conversion cohort."""
    sql = _classified() + """
        SELECT COUNT(*) AS installations,
               COUNTIF(signup_status = 'no_signup') AS no_signup,
               COUNTIF(signup_status = 'unknown') AS unknown,
               COUNTIF(signup_status = 'signup') AS signup,
               COUNTIF(signup_status = 'member') AS member,
               COUNTIF(instrumented_event_count > 0) AS detailed,
               COUNTIF(ARRAY_LENGTH(backend_account_ids) > 0) AS linked,
               MAX(last_event_at) AS latest_event_at,
               ARRAY(SELECT AS STRUCT app_version, COUNT(DISTINCT user_pseudo_id) AS installations
                       FROM raw_events GROUP BY app_version ORDER BY installations DESC, app_version) AS versions
          FROM classified
    """
    return _fetch(("coverage", str(start), str(end), app_version), sql, _parameters(start, end, app_version), 1)


def funnel(start: date, end: date, app_version: str) -> dict:
    # Aggregate all matching installations before any display limit. These are
    # mutually exclusive last observed stages, not inferred mandatory steps.
    sql = _classified(True) + """
        , eligible AS (SELECT * FROM classified WHERE signup_status != 'member'),
        dimension_counts AS (
          SELECT d.dimension, d.value, COUNT(*) AS visitors,
                 COUNTIF(signup_status = 'signup') AS signups,
                 COUNTIF(signup_status = 'no_signup') AS unconverted
            FROM eligible CROSS JOIN UNNEST([
              STRUCT('country' AS dimension, COALESCE(NULLIF(country, ''), 'unknown') AS value),
              STRUCT('app_language' AS dimension, COALESCE(NULLIF(app_language, ''), 'unknown') AS value),
              STRUCT('device_language' AS dimension, COALESCE(NULLIF(device_language, ''), 'unknown') AS value)
            ]) AS d
           GROUP BY d.dimension, d.value
        )
        SELECT COUNT(*) AS first_open_visitors,
               COUNTIF(signup_status = 'member') AS member_without_signup_visitors,
               COUNTIF(signup_status != 'member') AS eligible_visitors,
               COUNTIF(signup_status = 'signup') AS signup_visitors,
               COUNTIF(signup_status = 'no_signup') AS unconverted_visitors,
               COUNTIF(signup_status != 'member' AND instrumented_event_count > 0) AS instrumented_visitors,
               MAX(last_event_at) AS latest_event_at,
               ARRAY(SELECT AS STRUCT dropoff_stage AS stage, COUNT(*) AS visitors,
                            COUNTIF(last_problem IS NOT NULL) AS with_problem
                       FROM eligible WHERE signup_status = 'no_signup'
                      GROUP BY dropoff_stage ORDER BY visitors DESC, stage) AS dropoffs,
               ARRAY(SELECT AS STRUCT last_problem.event_name AS event_name,
                            last_problem.result AS result, last_problem.reason AS reason,
                            COUNT(*) AS visitors
                       FROM eligible WHERE signup_status = 'no_signup' AND last_problem IS NOT NULL
                      GROUP BY event_name, result, reason ORDER BY visitors DESC, event_name, result, reason
                      LIMIT 20) AS problems,
               ARRAY(SELECT AS STRUCT * FROM dimension_counts
                      QUALIFY ROW_NUMBER() OVER (PARTITION BY dimension ORDER BY visitors DESC, value) <= 20
                      ORDER BY dimension, visitors DESC, value) AS dimensions
          FROM classified
    """
    return _fetch(("funnel", str(start), str(end), app_version), sql, _parameters(start, end, app_version), 1)


def timeline(start: date, end: date, app_version: str, user_id: str) -> dict:
    sql = f"""
        WITH events AS ({_base()} AND user_pseudo_id = @user_id)
        SELECT * EXCEPT(user_pseudo_id, event_bundle_sequence_id, batch_event_index)
          FROM events
         ORDER BY event_timestamp, event_bundle_sequence_id, batch_event_index, event_index, event_name
         LIMIT 501
    """
    params = _parameters(start, end, app_version) + [bigquery.ScalarQueryParameter("user_id", "STRING", user_id)]
    return _fetch(("timeline", str(start), str(end), app_version, user_id), sql, params, 500)


def check_connection() -> None:
    """Deployment gate: validate auth, job permission and dataset metadata access."""
    settings = get_settings()
    if not settings.analytics_bigquery_enabled:
        return
    table = _table()  # Validate identifiers before composing the metadata query.
    dataset = table.removesuffix(".events_*`") + ".INFORMATION_SCHEMA.TABLES`"
    _execute(f"SELECT table_name FROM {dataset} LIMIT 1", [], 1)
    print("analytics reader check passed; daily event tables may still be pending")

"""Read-only operational aggregates from the platform database."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import defaultdict
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.reporting import get_reporting_db
from app.services.dashboard_cache import dashboard_cache
from app.config import get_settings

router = APIRouter(
    prefix="/api/v1/admin/dashboard",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)
page_router = APIRouter(tags=["admin-dashboard"])
_PAGE = Path(__file__).resolve().parents[2] / "static" / "dashboard.html"

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_START = date(2026, 10, 23)

# The platform stores PortOne/PayPal amounts in minor units, while Apple IAP and
# Google Play store the store's price in major units (Play: orders.get `total`,
# e.g. KRW 1000.00, INR 19.00). Unknown formats are excluded from monetary
# totals rather than guessed.
_MINOR_UNIT_EXPONENT = {"KRW": 0, "USD": 2, "JPY": 0, "EUR": 2, "GBP": 2, "AUD": 2, "CAD": 2}


def _paid_amount(provider: str | None, currency: str | None, amount) -> Decimal | None:
    if not currency or amount is None:
        return None
    if provider in ("apple", "google_play"):
        return Decimal(str(amount))
    if provider in ("portone", "paypal") and currency in _MINOR_UNIT_EXPONENT:
        return Decimal(str(amount)).scaleb(-_MINOR_UNIT_EXPONENT[currency])
    return None


@page_router.get("/admin/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard_page():
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"))


def _window(start: date, end: date) -> tuple[datetime, datetime]:
    if end < start or (end - start).days > 365:
        raise HTTPException(status_code=422, detail="날짜 범위는 1일부터 366일까지입니다.")
    return (
        datetime.combine(start, time.min, SEOUL).astimezone(timezone.utc),
        datetime.combine(end + timedelta(days=1), time.min, SEOUL).astimezone(timezone.utc),
    )


_INSIGHT_COHORT = """
WITH cohort AS MATERIALIZED (
    SELECT id, status, preferred_locale FROM member
     WHERE created_at >= :start_ts AND created_at < :end_ts
), calls AS (
    SELECT v.member_id, count(*) AS n,
           count(*) FILTER (WHERE v.mission_cleared IS TRUE) AS clears
      FROM video_chatting v JOIN cohort c ON c.id = v.member_id
     WHERE v.started_at >= :start_ts AND v.started_at < :end_ts
     GROUP BY v.member_id
), settlements AS (
    SELECT s.member_id,
           count(*) FILTER (WHERE s.outcome = 'PASS') AS passes,
           count(*) FILTER (WHERE s.outcome = 'FAIL') AS fails
      FROM member_stage_settlement s JOIN cohort c ON c.id = s.member_id
     WHERE s.applied_at >= :start_ts AND s.applied_at < :end_ts
     GROUP BY s.member_id
), feedback AS (
    SELECT f.member_id, count(*) AS n
      FROM member_feedback f JOIN cohort c ON c.id = f.member_id
     WHERE f.created_at >= :start_ts AND f.created_at < :end_ts
     GROUP BY f.member_id
), payments AS (
    -- 돈이 들지 않는 결제는 매출·주문에서 뺀다: Play 라이선스 테스트(store_environment='Test', 2026-11-04 — 테스트 구독은
    -- 5분마다 갱신된다)와 App Store 샌드박스(store_environment='Sandbox', 심사관·내부 테스트, 2026-11-07).
    SELECT p.party_id AS member_id, count(*) AS n
      FROM payment p JOIN cohort c ON c.id = p.party_id
     WHERE p.status = 'PAID' AND p.approved_at >= :start_ts AND p.approved_at < :end_ts
       AND coalesce(p.store_environment, '') NOT IN ('Test', 'Sandbox')
     GROUP BY p.party_id
), credit_use AS (
    SELECT h.party_id AS member_id, count(*) AS n
      FROM credit_history h JOIN cohort c ON c.id = h.party_id
     WHERE h.transaction_type = '사용'
       AND h.created_at >= :start_ts AND h.created_at < :end_ts
     GROUP BY h.party_id
)
SELECT c.status, c.preferred_locale,
       coalesce(v.n, 0) AS calls, coalesce(v.clears, 0) AS clears,
       coalesce(s.passes, 0) AS passes, coalesce(s.fails, 0) AS fails,
       coalesce(f.n, 0) AS feedback, coalesce(p.n, 0) AS paid_orders,
       coalesce(h.n, 0) AS credit_uses
  FROM cohort c
  LEFT JOIN calls v ON v.member_id = c.id
  LEFT JOIN settlements s ON s.member_id = c.id
  LEFT JOIN feedback f ON f.member_id = c.id
  LEFT JOIN payments p ON p.member_id = c.id
  LEFT JOIN credit_use h ON h.member_id = c.id
"""


def _empty_cohort(label: str) -> dict:
    return {
        "label": label, "members": 0, "called": 0, "cleared": 0,
        "passed": 0, "failed": 0, "feedback": 0,
        "payers": 0, "credit_users": 0,
    }


def _locale_region(locale: str | None) -> str:
    """Return only an explicit BCP 47 region; language alone is not a country."""
    if not locale:
        return "미상"
    parts = re.split(r"[-_]", locale)
    for part in parts[1:]:
        if re.fullmatch(r"[A-Za-z]{2}|[0-9]{3}", part):
            return part.upper()
    return "미상"


@router.get("/insights")
async def insights(
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    """Behavior of members created in the selected KST window, and credit flow."""
    end = end or datetime.now(SEOUL).date()
    start_ts, end_ts = _window(start, end)
    cache_key = ("insights", start.isoformat(), end.isoformat())
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    params = {"start_ts": start_ts, "end_ts": end_ts}
    rows = (await db.execute(text(_INSIGHT_COHORT), params)).mappings().all()
    cohorts = {key: _empty_cohort(key) for key in ("active", "guest", "other")}
    locales = defaultdict(lambda: _empty_cohort(""))
    regions = defaultdict(lambda: {"region": "", "members": 0, "active": 0, "guest": 0, "other": 0})
    for row in rows:
        status = row["status"] if row["status"] in ("active", "guest") else "other"
        region = _locale_region(row["preferred_locale"])
        regions[region]["region"] = region
        regions[region]["members"] += 1
        regions[region][status] += 1
        groups = [cohorts[status]]
        if status == "active":
            locale = row["preferred_locale"] or "미설정"
            locales[locale]["label"] = locale
            groups.append(locales[locale])
        for group in groups:
            group["members"] += 1
            for key, column in (
                ("called", "calls"), ("cleared", "clears"),
                ("passed", "passes"), ("failed", "fails"),
                ("feedback", "feedback"), ("payers", "paid_orders"),
                ("credit_users", "credit_uses"),
            ):
                group[key] += int(row[column] > 0)
    credit_rows = (await db.execute(text("""
        SELECT transaction_type, count(*) AS events,
               count(DISTINCT party_id) AS members,
               coalesce(sum(change_amount), 0) AS amount,
               coalesce(sum(paid_amount), 0) AS paid_amount,
               coalesce(sum(free_amount), 0) AS free_amount
          FROM credit_history
         WHERE created_at >= :start_ts AND created_at < :end_ts
         GROUP BY transaction_type ORDER BY transaction_type
    """), params)).mappings().all()
    result = {
        "start": start.isoformat(), "end": end.isoformat(),
        "as_of": datetime.now(timezone.utc).isoformat(),
        "cohorts": list(cohorts.values()),
        "locales": sorted(locales.values(), key=lambda item: item["members"], reverse=True)[:12],
        "regions": sorted(regions.values(), key=lambda item: (-item["members"], item["region"])),
        "region_source": "member.preferred_locale의 명시적 지역 코드 (실제 설치·거주 국가 아님)",
        "credit_flow": [
            {**dict(row), "amount": str(row["amount"]),
             "paid_amount": str(row["paid_amount"]), "free_amount": str(row["free_amount"])}
            for row in credit_rows
        ],
    }
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result


@router.get("/notification-permissions")
async def notification_permissions(db: AsyncSession = Depends(get_reporting_db)):
    """Count recently reported install permissions; unknown older installs are excluded."""
    cache_key = ("notification_permissions",)
    cached = dashboard_cache.get(cache_key)
    if cached is not None:
        return cached
    generation = dashboard_cache.generation()
    rows = (await db.execute(text("""
        SELECT p.platform, p.permission_status, m.status AS member_status,
               count(*) AS installations, count(DISTINCT p.member_id) AS members
          FROM member_notification_permission p
          JOIN member m ON m.id = p.member_id
         WHERE p.last_reported_at >= now() - interval '30 days'
         GROUP BY p.platform, p.permission_status, m.status
         ORDER BY p.platform, p.permission_status, m.status
    """))).mappings().all()
    totals = (await db.execute(text("""
        SELECT count(DISTINCT member_id) AS reported_members,
               count(DISTINCT member_id) FILTER (
                   WHERE permission_status IN ('authorized', 'provisional')
               ) AS allowed_members,
               count(*) AS reported_installations,
               count(*) FILTER (
                   WHERE permission_status IN ('authorized', 'provisional')
               ) AS allowed_installations
          FROM member_notification_permission
         WHERE last_reported_at >= now() - interval '30 days'
    """))).mappings().one()
    result = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "window_days": 30,
        "totals": dict(totals),
        "rows": [dict(row) for row in rows],
    }
    dashboard_cache.put(cache_key, result, generation)
    return result


@router.get("/overview")
async def overview(
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    """KST calendar days, inclusive. Every source is queried within one time window."""
    end = end or datetime.now(SEOUL).date()
    start_ts, end_ts = _window(start, end)
    cache_key = ("overview", start.isoformat(), end.isoformat())
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    params = {"start_ts": start_ts, "end_ts": end_ts}
    days = {
        (start + timedelta(days=offset)).isoformat(): {
            "date": (start + timedelta(days=offset)).isoformat(),
            "active_signups": 0,
            "guest_signups": 0,
            "other_signups": 0,
            "calls": 0,
            "cleared_calls": 0,
            "messages": 0,
            "passes": 0,
            "fails": 0,
            "paid_orders": 0,
            "credit_topups": 0,
            "credit_bonuses": 0,
            "credit_uses": 0,
            "feedback": 0,
        }
        for offset in range((end - start).days + 1)
    }

    queries = {
        "members": """
            SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day,
                   count(*) FILTER (WHERE status = 'active') AS active,
                   count(*) FILTER (WHERE status = 'guest') AS guest,
                   count(*) FILTER (WHERE status IS NULL OR status NOT IN ('active', 'guest')) AS other
              FROM member
             WHERE created_at >= :start_ts AND created_at < :end_ts
             GROUP BY 1 ORDER BY 1
        """,
        "calls": """
            SELECT (started_at AT TIME ZONE 'Asia/Seoul')::date AS day,
                   count(*) AS calls,
                   count(*) FILTER (WHERE mission_cleared IS TRUE) AS cleared
              FROM video_chatting
             WHERE started_at >= :start_ts AND started_at < :end_ts
             GROUP BY 1 ORDER BY 1
        """,
        "messages": """
            SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day, count(*) AS messages
              FROM chatting_history
             WHERE created_at >= :start_ts AND created_at < :end_ts
             GROUP BY 1 ORDER BY 1
        """,
        "settlements": """
            SELECT (applied_at AT TIME ZONE 'Asia/Seoul')::date AS day,
                   count(*) FILTER (WHERE outcome = 'PASS') AS passes,
                   count(*) FILTER (WHERE outcome = 'FAIL') AS fails
              FROM member_stage_settlement
             WHERE applied_at >= :start_ts AND applied_at < :end_ts
             GROUP BY 1 ORDER BY 1
        """,
        "payments": """
            SELECT (approved_at AT TIME ZONE 'Asia/Seoul')::date AS day, count(*) AS orders
              FROM payment
             WHERE status = 'PAID' AND approved_at >= :start_ts AND approved_at < :end_ts
               AND coalesce(store_environment, '') NOT IN ('Test', 'Sandbox')
             GROUP BY 1 ORDER BY 1
        """,
        "credits": """
            SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day,
                   count(*) FILTER (WHERE transaction_type = '충전') AS topups,
                   count(*) FILTER (WHERE transaction_type = '보너스') AS bonuses,
                   count(*) FILTER (WHERE transaction_type = '사용') AS uses
              FROM credit_history h
             WHERE created_at >= :start_ts AND created_at < :end_ts
               AND NOT EXISTS (SELECT 1 FROM payment tp WHERE h.reference_type = 'payment'
                                  AND tp.id::text = h.reference_id::text AND tp.store_environment IN ('Test', 'Sandbox'))
             GROUP BY 1 ORDER BY 1
        """,
        "feedback": """
            SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day, count(*) AS feedback
              FROM member_feedback
             WHERE created_at >= :start_ts AND created_at < :end_ts
             GROUP BY 1 ORDER BY 1
        """,
    }

    for name, sql in queries.items():
        rows = (await db.execute(text(sql), params)).mappings().all()
        for row in rows:
            day = days[row["day"].isoformat()]
            if name == "members":
                day.update(active_signups=row["active"], guest_signups=row["guest"], other_signups=row["other"])
            elif name == "calls":
                day.update(calls=row["calls"], cleared_calls=row["cleared"])
            elif name == "messages":
                day["messages"] = row["messages"]
            elif name == "settlements":
                day.update(passes=row["passes"], fails=row["fails"])
            elif name == "payments":
                day["paid_orders"] = row["orders"]
            elif name == "credits":
                day.update(credit_topups=row["topups"], credit_bonuses=row["bonuses"], credit_uses=row["uses"])
            elif name == "feedback":
                day["feedback"] = row["feedback"]

    payment_rows = (await db.execute(text("""
        SELECT provider, currency, count(amount) AS priced_orders, sum(amount) AS amount
          FROM payment
         WHERE status = 'PAID' AND approved_at >= :start_ts AND approved_at < :end_ts
           AND coalesce(store_environment, '') NOT IN ('Test', 'Sandbox')
         GROUP BY provider, currency ORDER BY provider, currency
    """), params)).mappings().all()

    paid_amounts = {}
    known_paid_orders = 0
    for row in payment_rows:
        amount = _paid_amount(row["provider"], row["currency"], row["amount"])
        if amount is None:
            continue
        currency = row["currency"]
        summary = paid_amounts.setdefault(currency, {"currency": currency, "orders": 0, "amount": Decimal(0)})
        summary["orders"] += row["priced_orders"]
        summary["amount"] += amount
        known_paid_orders += row["priced_orders"]

    daily = list(days.values())
    totals = {key: sum(day[key] for day in daily) for key in daily[0] if key != "date"}
    result = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "timezone": "Asia/Seoul",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "totals": totals,
        "paid_amounts": [
            {**summary, "amount": str(summary["amount"])}
            for _, summary in sorted(paid_amounts.items())
        ],
        "unpriced_paid_orders": totals["paid_orders"] - known_paid_orders,
        "daily": daily,
    }
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result

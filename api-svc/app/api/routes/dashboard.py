"""Read-only operational aggregates from the platform database."""

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
             GROUP BY 1 ORDER BY 1
        """,
        "credits": """
            SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day,
                   count(*) FILTER (WHERE transaction_type = '충전') AS topups,
                   count(*) FILTER (WHERE transaction_type = '보너스') AS bonuses,
                   count(*) FILTER (WHERE transaction_type = '사용') AS uses
              FROM credit_history
             WHERE created_at >= :start_ts AND created_at < :end_ts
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
        SELECT coalesce(currency, 'UNKNOWN') AS currency, count(*) AS orders,
               coalesce(sum(amount), 0) AS amount
          FROM payment
         WHERE status = 'PAID' AND approved_at >= :start_ts AND approved_at < :end_ts
         GROUP BY 1 ORDER BY 1
    """), params)).mappings().all()

    daily = list(days.values())
    totals = {key: sum(day[key] for day in daily) for key in daily[0] if key != "date"}
    result = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "timezone": "Asia/Seoul",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "totals": totals,
        "paid_amounts": [
            {"currency": row["currency"], "orders": row["orders"], "amount": str(row["amount"])}
            for row in payment_rows
        ],
        "daily": daily,
    }
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result

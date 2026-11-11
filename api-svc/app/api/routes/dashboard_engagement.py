"""Retention, usage depth and per-character content aggregates (read-only).

Activity means a member started a call or sent a chat message (sender_type='user')
on a KST calendar day. Opening the app without doing either is not recorded in the
platform database, so it is not activity here.

Call length is not reported. A call row stays open across screen exits and re-entries
until /end or /abandon (resumable calls), so ended_at − started_at includes time away
from the call and is not talk time.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.routes.dashboard import DEFAULT_START, SEOUL, _window
from app.config import get_settings
from app.db.reporting import get_reporting_db
from app.services.dashboard_cache import dashboard_cache

router = APIRouter(
    prefix="/api/v1/admin/dashboard",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)

RETENTION_DAYS = (1, 7, 30)
GROUPS = ("active", "guest", "other")

_ACTIVITY = """
activity AS MATERIALIZED (
    SELECT DISTINCT member_id, day FROM (
        SELECT v.member_id, (v.started_at AT TIME ZONE 'Asia/Seoul')::date AS day
          FROM video_chatting v
         WHERE v.started_at >= :activity_start_ts AND v.started_at < :activity_end_ts
        UNION ALL
        SELECT r.member_id, (h.created_at AT TIME ZONE 'Asia/Seoul')::date AS day
          FROM chatting_history h JOIN chatting_room r ON r.id = h.chatting_room_id
         WHERE h.sender_type = 'user'
           AND h.created_at >= :activity_start_ts AND h.created_at < :activity_end_ts
    ) events
)
"""

_RETENTION_COHORTS = f"""
WITH {_ACTIVITY}, cohort AS MATERIALIZED (
    SELECT id, (created_at AT TIME ZONE 'Asia/Seoul')::date AS signup_day,
           CASE WHEN status IN ('active', 'guest') THEN status ELSE 'other' END AS member_group
      FROM member
     WHERE created_at >= :start_ts AND created_at < :end_ts
), flags AS (
    SELECT c.id, c.signup_day, c.member_group,
           coalesce(bool_or(a.day = c.signup_day + 1), false) AS d1,
           coalesce(bool_or(a.day = c.signup_day + 7), false) AS d7,
           coalesce(bool_or(a.day = c.signup_day + 30), false) AS d30
      FROM cohort c LEFT JOIN activity a ON a.member_id = c.id
     GROUP BY c.id, c.signup_day, c.member_group
)
SELECT signup_day, member_group, count(*) AS members,
       count(*) FILTER (WHERE d1) AS d1,
       count(*) FILTER (WHERE d7) AS d7,
       count(*) FILTER (WHERE d30) AS d30
  FROM flags
 GROUP BY signup_day, member_group
 ORDER BY signup_day, member_group
"""

_ACTIVE_DAYS = f"""
WITH {_ACTIVITY}
SELECT a.day,
       CASE WHEN m.status IN ('active', 'guest') THEN m.status ELSE 'other' END AS member_group,
       count(*) AS members
  FROM activity a JOIN member m ON m.id = a.member_id
 WHERE a.day >= :daily_start AND a.day <= :end_day
 GROUP BY 1, 2
 ORDER BY 1, 2
"""

_ACTIVE_WINDOWS = f"""
WITH {_ACTIVITY}
SELECT count(DISTINCT member_id) FILTER (WHERE day = :end_day) AS dau,
       count(DISTINCT member_id) FILTER (WHERE day > :end_day - 7) AS wau,
       count(DISTINCT member_id) FILTER (WHERE day > :end_day - 30) AS mau
  FROM activity
 WHERE day <= :end_day
"""

_CALLS = """
calls AS MATERIALIZED (
    SELECT member_id, character_id, mission_stage, mission_cleared, billed_minutes
      FROM video_chatting
     WHERE started_at >= :start_ts AND started_at < :end_ts
)
"""

_USAGE_SUMMARY = f"""
WITH {_CALLS}
SELECT count(*) AS calls,
       count(DISTINCT member_id) AS callers,
       count(*) FILTER (WHERE billed_minutes > 0) AS billed_calls,
       coalesce(sum(billed_minutes), 0) AS billed_minutes
  FROM calls
"""

# Inclusive upper bounds; the last bucket is open-ended.
CALL_COUNT_BUCKETS = (("1회", 1), ("2회", 2), ("3–5회", 5), ("6–10회", 10), ("11회 이상", None))


def _bucket_case(column: str, buckets) -> str:
    arms = " ".join(
        f"WHEN {column} <= {limit} THEN {index}"
        for index, (_, limit) in enumerate(buckets) if limit is not None
    )
    return f"CASE {arms} ELSE {len(buckets) - 1} END"


_USAGE_PER_CALLER = f"""
WITH {_CALLS}, per_member AS (
    SELECT member_id, count(*) AS n FROM calls GROUP BY member_id
)
SELECT {_bucket_case("n", CALL_COUNT_BUCKETS)} AS bucket, count(*) AS members
  FROM per_member
 GROUP BY 1 ORDER BY 1
"""

_CONTENT_CHARACTERS = f"""
WITH {_CALLS}, call_agg AS (
    SELECT character_id, count(*) AS calls, count(DISTINCT member_id) AS callers,
           count(*) FILTER (WHERE mission_cleared IS TRUE) AS cleared_calls,
           coalesce(sum(billed_minutes), 0) AS billed_minutes
      FROM calls GROUP BY character_id
), chat_agg AS (
    SELECT r.character_id, count(*) AS messages, count(DISTINCT r.member_id) AS chatters
      FROM chatting_history h JOIN chatting_room r ON r.id = h.chatting_room_id
     WHERE h.sender_type = 'user' AND h.video_chatting_id IS NULL
       AND h.created_at >= :start_ts AND h.created_at < :end_ts
     GROUP BY r.character_id
), settlement_agg AS (
    SELECT character_id,
           count(*) FILTER (WHERE outcome = 'PASS') AS passes,
           count(*) FILTER (WHERE outcome = 'FAIL') AS fails
      FROM member_stage_settlement
     WHERE applied_at >= :start_ts AND applied_at < :end_ts
     GROUP BY character_id
), keys AS (
    SELECT character_id FROM call_agg
    UNION SELECT character_id FROM chat_agg
    UNION SELECT character_id FROM settlement_agg
)
SELECT k.character_id, ch.name,
       coalesce(c.calls, 0) AS calls, coalesce(c.callers, 0) AS callers,
       coalesce(c.cleared_calls, 0) AS cleared_calls,
       coalesce(c.billed_minutes, 0) AS billed_minutes,
       coalesce(m.messages, 0) AS messages, coalesce(m.chatters, 0) AS chatters,
       coalesce(s.passes, 0) AS passes, coalesce(s.fails, 0) AS fails
  FROM keys k
  LEFT JOIN "character" ch ON ch.id = k.character_id
  LEFT JOIN call_agg c ON c.character_id = k.character_id
  LEFT JOIN chat_agg m ON m.character_id = k.character_id
  LEFT JOIN settlement_agg s ON s.character_id = k.character_id
 WHERE k.character_id IS NOT NULL
 ORDER BY calls DESC, messages DESC, k.character_id
"""

_CONTENT_STAGES = f"""
WITH {_CALLS}, member_stage AS (
    SELECT character_id, mission_stage, member_id, count(*) AS attempts,
           bool_or(mission_cleared IS TRUE) AS cleared
      FROM calls WHERE mission_stage IS NOT NULL
     GROUP BY character_id, mission_stage, member_id
), last_stage AS (
    SELECT character_id, member_id, max(mission_stage) AS top_stage
      FROM member_stage GROUP BY character_id, member_id
)
SELECT s.character_id, s.mission_stage,
       count(*) AS members, sum(s.attempts) AS calls,
       count(*) FILTER (WHERE s.cleared) AS cleared_members,
       count(*) FILTER (WHERE NOT s.cleared AND l.top_stage = s.mission_stage) AS stopped_members
  FROM member_stage s
  JOIN last_stage l ON l.character_id = s.character_id AND l.member_id = s.member_id
 GROUP BY s.character_id, s.mission_stage
 ORDER BY s.character_id, s.mission_stage
"""


def _today() -> date:
    return datetime.now(SEOUL).date()


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), SEOUL).astimezone(timezone.utc)


async def _cached(key: tuple, build):
    if not get_settings().debug:
        cached = dashboard_cache.get(key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    result = await build()
    if not get_settings().debug:
        dashboard_cache.put(key, result, generation)
    return result


@router.get("/retention")
async def retention(
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    """Signup-day cohorts: share active exactly N KST days after signup, plus active members."""
    today = _today()
    end = end or today
    start_ts, end_ts = _window(start, end)

    async def build():
        daily_start = start
        activity_start = min(start, end - timedelta(days=29))
        params = {
            "start_ts": start_ts, "end_ts": end_ts,
            "activity_start_ts": _midnight(activity_start),
            "activity_end_ts": _midnight(end + timedelta(days=max(RETENTION_DAYS) + 1)),
            "daily_start": daily_start, "end_day": end,
        }
        cohort_rows = (await db.execute(text(_RETENTION_COHORTS), params)).mappings().all()
        day_rows = (await db.execute(text(_ACTIVE_DAYS), params)).mappings().all()
        windows = (await db.execute(text(_ACTIVE_WINDOWS), params)).mappings().one()

        cohorts: dict[str, dict] = {}
        summary = {
            group: {"group": group, **{f"d{n}": {"members": 0, "retained": 0} for n in RETENTION_DAYS}}
            for group in GROUPS
        }
        for row in cohort_rows:
            signup_day = row["signup_day"]
            entry = cohorts.setdefault(signup_day.isoformat(), {
                "date": signup_day.isoformat(), "members": 0,
                **{f"d{n}": None for n in RETENTION_DAYS},
                "groups": {group: 0 for group in GROUPS},
            })
            entry["members"] += row["members"]
            entry["groups"][row["member_group"]] += row["members"]
            for n in RETENTION_DAYS:
                # Only days that have fully passed in KST are observable.
                if signup_day + timedelta(days=n) >= today:
                    continue
                key = f"d{n}"
                entry[key] = (entry[key] or 0) + row[key]
                summary[row["member_group"]][key]["members"] += row["members"]
                summary[row["member_group"]][key]["retained"] += row[key]

        daily = {
            (start + timedelta(days=offset)).isoformat(): {
                "date": (start + timedelta(days=offset)).isoformat(),
                **{group: 0 for group in GROUPS}, "total": 0,
            }
            for offset in range((end - start).days + 1)
        }
        for row in day_rows:
            day = daily[row["day"].isoformat()]
            day[row["member_group"]] += row["members"]
            day["total"] += row["members"]

        return {
            "start": start.isoformat(), "end": end.isoformat(),
            "as_of": datetime.now(timezone.utc).isoformat(),
            "retention_days": list(RETENTION_DAYS),
            "summary": list(summary.values()),
            "cohorts": list(cohorts.values()),
            "daily_active": list(daily.values()),
            "active_windows": {"end": end.isoformat(), **dict(windows)},
        }

    return await _cached(("retention", start.isoformat(), end.isoformat(), today.isoformat()), build)


@router.get("/usage")
async def usage(
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    """Calls, callers, calls per caller and billed minutes for calls started in the window."""
    end = end or _today()
    start_ts, end_ts = _window(start, end)

    async def build():
        params = {"start_ts": start_ts, "end_ts": end_ts}
        summary = dict((await db.execute(text(_USAGE_SUMMARY), params)).mappings().one())
        per_caller = {row["bucket"]: row["members"]
                      for row in (await db.execute(text(_USAGE_PER_CALLER), params)).mappings().all()}
        callers = summary["callers"]
        summary["calls_per_caller"] = round(summary["calls"] / callers, 2) if callers else None
        return {
            "start": start.isoformat(), "end": end.isoformat(),
            "as_of": datetime.now(timezone.utc).isoformat(),
            "summary": summary,
            "calls_per_caller_buckets": [
                {"label": label, "members": per_caller.get(index, 0)}
                for index, (label, _) in enumerate(CALL_COUNT_BUCKETS)
            ],
        }

    return await _cached(("usage", start.isoformat(), end.isoformat()), build)


@router.get("/content")
async def content(
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    """Per-character calls, chat messages and settlements, and per-stage progress."""
    end = end or _today()
    start_ts, end_ts = _window(start, end)

    async def build():
        params = {"start_ts": start_ts, "end_ts": end_ts}
        characters = [
            dict(row) for row in (await db.execute(text(_CONTENT_CHARACTERS), params)).mappings().all()
        ]
        names = {row["character_id"]: row["name"] for row in characters}
        stages = defaultdict(list)
        for row in (await db.execute(text(_CONTENT_STAGES), params)).mappings().all():
            stages[row["character_id"]].append({
                "stage": row["mission_stage"], "members": row["members"], "calls": int(row["calls"]),
                "cleared_members": row["cleared_members"], "stopped_members": row["stopped_members"],
            })
        return {
            "start": start.isoformat(), "end": end.isoformat(),
            "as_of": datetime.now(timezone.utc).isoformat(),
            "characters": characters,
            "stages": [
                {"character_id": character_id, "name": names.get(character_id), "stages": rows}
                for character_id, rows in stages.items()
            ],
        }

    return await _cached(("content", start.isoformat(), end.isoformat()), build)

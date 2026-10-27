"""Member-scoped, bounded reads of chat-svc call transcripts."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.routes.dashboard import DEFAULT_START, _window
from app.config import get_settings
from app.db.chat_reporting import get_chat_reporting_db
from app.services.dashboard_cache import dashboard_cache

router = APIRouter(
    prefix="/api/v1/admin/dashboard/members",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)


@router.get("/{member_id}/call-runs")
async def call_runs(
    member_id: int,
    before_started_at: datetime | None = Query(None),
    before_run_id: str | None = Query(None, max_length=128),
    limit: int = Query(20, ge=1, le=50),
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_chat_reporting_db),
):
    if member_id < 1:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    if (before_started_at is None) != (before_run_id is None):
        raise HTTPException(status_code=422, detail="통화 페이지 커서가 올바르지 않습니다.")
    start_ts, end_ts = _window(start, end or datetime.now(ZoneInfo("Asia/Seoul")).date())
    cache_key = ("call_runs", member_id, before_started_at, before_run_id, limit, start_ts, end_ts)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    cursor = "AND (started_at, id) < (:before_started_at, :before_run_id)" if before_run_id else ""
    rows = (await db.execute(text(f"""
        SELECT id AS run_id, character_uid, chapter_uid, locale, status,
               started_at, completed_at, opening_dialogue, current_turn_no
          FROM runtime.chapter_runs
         WHERE user_id = :user_id AND started_at >= :start_ts
           AND started_at < :end_ts {cursor}
         ORDER BY started_at DESC, id DESC LIMIT :limit
    """), {
        "user_id": str(member_id), "before_started_at": before_started_at,
        "before_run_id": before_run_id, "start_ts": start_ts,
        "end_ts": end_ts, "limit": limit + 1,
    })).mappings().all()
    items = [dict(row) for row in rows[:limit]]
    result = {
        "items": items,
        "next_before_started_at": items[-1]["started_at"] if len(rows) > limit else None,
        "next_before_run_id": items[-1]["run_id"] if len(rows) > limit else None,
    }
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result


@router.get("/{member_id}/call-runs/{run_id}/turns")
async def call_turns(
    member_id: int,
    run_id: str,
    after_turn_no: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=50),
    db: AsyncSession = Depends(get_chat_reporting_db),
):
    if member_id < 1 or not 1 <= len(run_id) <= 128:
        raise HTTPException(status_code=404, detail="통화 기록을 찾을 수 없습니다.")
    cache_key = ("call_turns", member_id, run_id, after_turn_no, limit)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    run = (await db.execute(text("""
        SELECT id AS run_id, character_uid, chapter_uid, locale, status,
               started_at, completed_at, opening_dialogue, current_turn_no
          FROM runtime.chapter_runs
         WHERE id = :run_id AND user_id = :user_id
    """), {"run_id": run_id, "user_id": str(member_id)})).mappings().first()
    if run is None:
        raise HTTPException(status_code=404, detail="통화 기록을 찾을 수 없습니다.")
    rows = (await db.execute(text("""
        SELECT turn_no, created_at, route, user_message, character_dialogue
          FROM runtime.dialogue_turns
         WHERE run_id = :run_id AND turn_no > :after_turn_no
         ORDER BY turn_no LIMIT :limit
    """), {"run_id": run_id, "after_turn_no": after_turn_no, "limit": limit + 1})).mappings().all()
    items = [dict(row) for row in rows[:limit]]
    result = {
        "run": dict(run), "items": items,
        "next_after_turn_no": items[-1]["turn_no"] if len(rows) > limit else None,
    }
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result

"""Bounded, read-only member investigation endpoints for the dev dashboard."""

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.reporting import get_reporting_db
from app.api.routes.dashboard import DEFAULT_START, _window

router = APIRouter(
    prefix="/api/v1/admin/dashboard",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)
page_router = APIRouter(tags=["admin-dashboard"])
_PAGE = Path(__file__).resolve().parents[2] / "static" / "dashboard_members.html"


@page_router.get("/admin/members", response_class=HTMLResponse, include_in_schema=False)
def members_page():
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"))


@router.get("/members")
async def members(
    before_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_reporting_db),
):
    condition = "AND m.id < :before_id" if before_id is not None else ""
    rows = (await db.execute(text(f"""
        SELECT m.id, m.status, m.nickname, m.created_at,
               coalesce(c.paid_credit, 0) AS paid_credit,
               coalesce(c.free_credit, 0) AS free_credit
          FROM member m LEFT JOIN user_credit c ON c.user_id = m.id
         WHERE 1=1 {condition}
         ORDER BY m.id DESC LIMIT :limit
    """), {"before_id": before_id, "limit": limit + 1})).mappings().all()
    return _page(rows, limit)


@router.get("/members/{member_id}")
async def member_detail(
    member_id: int,
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    member = (await db.execute(text("""
        SELECT m.id, m.nickname, m.status, m.created_at, m.preferred_locale,
               coalesce(c.paid_credit, 0) AS paid_credit,
               coalesce(c.free_credit, 0) AS free_credit,
               coalesce(c.total_credit, 0) AS total_credit
          FROM member m LEFT JOIN user_credit c ON c.user_id = m.id
         WHERE m.id = :member_id
    """), {"member_id": member_id})).mappings().first()
    if member is None:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    return dict(member)


_EVENTS = {
    "credits": """
        SELECT id, created_at, transaction_type, change_amount, paid_amount,
               free_amount, paid_balance_after, free_balance_after,
               reason, reference_type, reference_id
          FROM credit_history
         WHERE member_id = :member_id AND created_at >= :start_ts
           AND created_at < :end_ts {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
    "payments": """
        SELECT id, created_at, approved_at, cancelled_at, status, provider,
               order_no, currency, amount::text AS amount, cancelled_amount,
               granted_paid_credit, granted_bonus_credit, store_environment,
               store_product_id, result_code, result_msg
          FROM payment
         WHERE member_id = :member_id
           AND (created_at >= :start_ts AND created_at < :end_ts
                OR approved_at >= :start_ts AND approved_at < :end_ts
                OR cancelled_at >= :start_ts AND cancelled_at < :end_ts) {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
    "calls": """
        SELECT id, started_at, ended_at, status, character_id,
               mission_stage, mission_cleared
          FROM video_chatting
         WHERE member_id = :member_id AND started_at >= :start_ts
           AND started_at < :end_ts {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
    "messages": """
        SELECT h.id, h.created_at, h.occurred_at, h.chatting_room_id,
               h.video_chatting_id, r.character_id, h.sender_type,
               h.message_type, h.content
          FROM chatting_history h
          JOIN chatting_room r ON r.id = h.chatting_room_id
         WHERE r.member_id = :member_id AND h.created_at >= :start_ts
           AND h.created_at < :end_ts {cursor}
         ORDER BY h.id DESC LIMIT :limit
    """,
    "settlements": """
        SELECT id, applied_at, character_id, stage_uid::text AS stage_uid,
               run_id, outcome, axes
          FROM member_stage_settlement
         WHERE member_id = :member_id AND applied_at >= :start_ts
           AND applied_at < :end_ts {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
    "feedback": """
        SELECT id, created_at, rating, comment, platform, locale, granted
          FROM member_feedback
         WHERE member_id = :member_id AND created_at >= :start_ts
           AND created_at < :end_ts {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
}


def _page(rows, limit: int):
    items = [dict(row) for row in rows[:limit]]
    return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}


@router.get("/members/{member_id}/events/{kind}")
async def member_events(
    member_id: int,
    kind: str,
    before_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1 or kind not in _EVENTS:
        raise HTTPException(status_code=404, detail="기록을 찾을 수 없습니다.")
    column = "h.id" if kind == "messages" else "id"
    cursor = f"AND {column} < :before_id" if before_id is not None else ""
    sql = _EVENTS[kind].format(cursor=cursor)
    start_ts, end_ts = _window(start, end or datetime.now(ZoneInfo("Asia/Seoul")).date())
    rows = (await db.execute(text(sql), {
        "member_id": member_id, "before_id": before_id, "limit": limit + 1,
        "start_ts": start_ts, "end_ts": end_ts,
    })).mappings().all()
    return _page(rows, limit)

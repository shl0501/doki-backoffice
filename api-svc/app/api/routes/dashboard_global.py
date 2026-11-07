"""Read-only, paginated activity across all members in the dev dashboard."""

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.routes.dashboard import DEFAULT_START, _window
from app.api.routes.dashboard_detail import _page
from app.config import get_settings
from app.db.reporting import get_reporting_db
from app.services.dashboard_cache import dashboard_cache

router = APIRouter(
    prefix="/api/v1/admin/dashboard",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)
page_router = APIRouter(tags=["admin-dashboard"])
_PAGE = Path(__file__).resolve().parents[2] / "static" / "dashboard_records.html"


@page_router.get("/admin/records", response_class=HTMLResponse, include_in_schema=False)
def records_page():
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"))


# Each query reads only the requested date window and one cursor page. The
# aliases are fixed here; request values are always bound parameters.
_RECORDS = {
    "feedback": ("f", """
        SELECT f.id, f.member_id, m.nickname, m.status AS member_status,
               f.created_at, f.rating, f.comment, f.platform, f.locale, f.granted
          FROM member_feedback f JOIN member m ON m.id = f.member_id
         WHERE f.created_at >= :start_ts AND f.created_at < :end_ts
           {status} {cursor}
         ORDER BY f.id DESC LIMIT :limit
    """),
    "payments": ("p", """
        SELECT p.id, p.party_id AS member_id, m.nickname, m.status AS member_status,
               p.created_at, p.approved_at, p.cancelled_at, p.status, p.provider,
               p.order_no, p.currency, p.amount::text AS amount, p.cancelled_amount,
               p.granted_paid_credit, p.granted_bonus_credit, p.store_environment,
               p.store_product_id, p.result_code, p.result_msg
          FROM payment p JOIN member m ON m.id = p.party_id
         WHERE ((p.created_at >= :start_ts AND p.created_at < :end_ts)
             OR (p.approved_at >= :start_ts AND p.approved_at < :end_ts)
             OR (p.cancelled_at >= :start_ts AND p.cancelled_at < :end_ts))
           AND coalesce(p.store_environment, '') NOT IN ('Test', 'Sandbox')
           {status} {cursor}
         ORDER BY p.id DESC LIMIT :limit
    """),
    "credits": ("h", """
        SELECT h.id, h.party_id AS member_id, m.nickname, m.status AS member_status,
               h.created_at, h.transaction_type, h.change_amount, h.paid_amount,
               h.free_amount, h.paid_balance_after, h.free_balance_after,
               h.reason, h.reference_type, h.reference_id
          FROM credit_history h JOIN member m ON m.id = h.party_id
         WHERE h.created_at >= :start_ts AND h.created_at < :end_ts
           AND NOT EXISTS (SELECT 1 FROM payment tp WHERE h.reference_type = 'payment'
                              AND tp.id::text = h.reference_id::text AND tp.store_environment IN ('Test', 'Sandbox'))
           {status} {cursor}
         ORDER BY h.id DESC LIMIT :limit
    """),
    "calls": ("v", """
        SELECT v.id, v.member_id, m.nickname, m.status AS member_status,
               v.started_at, v.ended_at, v.status, v.character_id,
               v.mission_stage, v.mission_cleared
          FROM video_chatting v JOIN member m ON m.id = v.member_id
         WHERE v.started_at >= :start_ts AND v.started_at < :end_ts
           {status} {cursor}
         ORDER BY v.id DESC LIMIT :limit
    """),
    "messages": ("h", """
        SELECT h.id, r.member_id, m.nickname, m.status AS member_status,
               h.created_at, h.occurred_at, h.chatting_room_id,
               h.video_chatting_id, r.character_id, h.sender_type, h.content
          FROM chatting_history h
          JOIN chatting_room r ON r.id = h.chatting_room_id
          JOIN member m ON m.id = r.member_id
         WHERE h.created_at >= :start_ts AND h.created_at < :end_ts
           AND h.message_type = 'text' AND h.content IS NOT NULL
           AND btrim(h.content) <> '' {status} {cursor}
         ORDER BY h.id DESC LIMIT :limit
    """),
    "settlements": ("s", """
        SELECT s.id, s.member_id, m.nickname, m.status AS member_status,
               s.applied_at, s.character_id, s.stage_uid::text AS stage_uid,
               s.run_id, s.outcome, s.axes
          FROM member_stage_settlement s JOIN member m ON m.id = s.member_id
         WHERE s.applied_at >= :start_ts AND s.applied_at < :end_ts
           {status} {cursor}
         ORDER BY s.id DESC LIMIT :limit
    """),
}


@router.get("/records/{kind}")
async def global_records(
    kind: str,
    before_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    status: str | None = Query(None, pattern="^(active|guest)$"),
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    if kind not in _RECORDS:
        raise HTTPException(status_code=404, detail="기록 종류를 찾을 수 없습니다.")
    start_ts, end_ts = _window(start, end or datetime.now(ZoneInfo("Asia/Seoul")).date())
    cache_key = ("global_records", kind, before_id, limit, status, start_ts, end_ts)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    alias, query = _RECORDS[kind]
    sql = query.format(
        status="AND m.status = :status" if status else "",
        cursor=f"AND {alias}.id < :before_id" if before_id is not None else "",
    )
    rows = (await db.execute(text(sql), {
        "start_ts": start_ts, "end_ts": end_ts, "status": status,
        "before_id": before_id, "limit": limit + 1,
    })).mappings().all()
    result = _page(rows, limit)
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result

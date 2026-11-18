"""Bounded, read-only member investigation endpoints for the dev dashboard."""

import asyncio
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
import boto3
from botocore.config import Config
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.reporting import get_reporting_db
from app.api.routes.dashboard import DEFAULT_START, _window
from app.config import get_settings
from app.services.dashboard_cache import dashboard_cache

router = APIRouter(
    prefix="/api/v1/admin/dashboard",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin)],
)
page_router = APIRouter(tags=["admin-dashboard"])
_PAGE = Path(__file__).resolve().parents[2] / "static" / "dashboard_members.html"


@page_router.get("/admin/members", response_class=HTMLResponse, include_in_schema=False)
def members_page(view: str | None = None):
    page = _PAGE.with_name("dashboard_records.html") if view == "all" else _PAGE
    if view == "journeys":
        page = _PAGE.with_name("dashboard_journeys.html")
    return HTMLResponse(page.read_text(encoding="utf-8"))


@router.get("/members")
async def members(
    before_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    status: str | None = Query(None, pattern="^(active|guest)$"),
    has_messages: bool = Query(False),
    has_feedback: bool = Query(False),
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    condition = "AND m.id < :before_id" if before_id is not None else ""
    status_condition = "AND m.status = :status" if status else ""
    history_condition = """
        AND EXISTS (
            SELECT 1 FROM chatting_room r JOIN chatting_history h ON h.chatting_room_id = r.id
             WHERE r.member_id = m.id AND h.created_at >= :start_ts AND h.created_at < :end_ts
               AND h.message_type = 'text' AND h.content IS NOT NULL AND btrim(h.content) <> ''
        )
    """ if has_messages else ""
    feedback_condition = """
        AND EXISTS (
            SELECT 1 FROM member_feedback f
             WHERE f.member_id = m.id AND f.created_at >= :start_ts AND f.created_at < :end_ts
        )
    """ if has_feedback else ""
    start_ts, end_ts = _window(start, end or datetime.now(ZoneInfo("Asia/Seoul")).date())
    cache_key = ("members", before_id, limit, status, has_messages, has_feedback, start_ts, end_ts)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    rows = (await db.execute(text(f"""
        SELECT m.id, m.status, m.nickname, m.created_at,
               coalesce(c.paid_credit, 0) AS paid_credit,
               coalesce(c.free_credit, 0) AS free_credit
          FROM member m LEFT JOIN user_credit c ON c.party_id = m.id
         WHERE 1=1 {condition} {status_condition} {history_condition} {feedback_condition}
         ORDER BY m.id DESC LIMIT :limit
    """), {"before_id": before_id, "limit": limit + 1, "status": status,
           "start_ts": start_ts, "end_ts": end_ts})).mappings().all()
    result = _page(rows, limit)
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result


class TranslationRequest(BaseModel):
    message_ids: list[int] = Field(min_length=1, max_length=20)


class FeedbackTranslationRequest(BaseModel):
    feedback_id: int = Field(ge=1)


def _translate(text_value: str) -> dict:
    client = boto3.client("translate", region_name="ap-northeast-2", config=Config(
        connect_timeout=3, read_timeout=8, retries={"max_attempts": 1},
    ))
    result = client.translate_text(Text=text_value, SourceLanguageCode="auto", TargetLanguageCode="ko")
    return {"text": result["TranslatedText"], "source_language": result["SourceLanguageCode"]}


@router.post("/members/{member_id}/translate")
async def translate_messages(
    member_id: int,
    body: TranslationRequest,
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1 or len(set(body.message_ids)) != len(body.message_ids) or any(i < 1 for i in body.message_ids):
        raise HTTPException(status_code=422, detail="올바른 대화 ID를 입력하세요.")
    rows = (await db.execute(text("""
        SELECT h.id, h.content FROM chatting_history h
          JOIN chatting_room r ON r.id = h.chatting_room_id
         WHERE r.member_id = :member_id AND h.id = ANY(:message_ids)
           AND h.message_type = 'text' AND h.content IS NOT NULL
    """), {"member_id": member_id, "message_ids": body.message_ids})).mappings().all()
    if len(rows) != len(body.message_ids):
        raise HTTPException(status_code=404, detail="대화 기록을 찾을 수 없습니다.")
    if any(len(row["content"].encode("utf-8")) > 9000 for row in rows):
        raise HTTPException(status_code=422, detail="번역 가능한 메시지 길이를 초과했습니다.")
    cache_key = ("translation", member_id, tuple(sorted(body.message_ids)))
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    semaphore = asyncio.Semaphore(4)

    async def one(row):
        async with semaphore:
            try:
                translated = await asyncio.to_thread(_translate, row["content"])
                return {"id": row["id"], **translated}
            except Exception:
                return {"id": row["id"], "error": "번역 서비스를 사용할 수 없습니다."}

    result = {"items": await asyncio.gather(*(one(row) for row in rows))}
    if not get_settings().debug and all("error" not in item for item in result["items"]):
        dashboard_cache.put(cache_key, result, generation)
    return result


@router.post("/members/{member_id}/translate-feedback")
async def translate_feedback(
    member_id: int,
    body: FeedbackTranslationRequest,
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    row = (await db.execute(text("""
        SELECT id, comment FROM member_feedback
         WHERE member_id = :member_id AND id = :feedback_id
    """), {"member_id": member_id, "feedback_id": body.feedback_id})).mappings().first()
    if row is None or not row["comment"] or not row["comment"].strip():
        raise HTTPException(status_code=404, detail="번역할 피드백 댓글이 없습니다.")
    if len(row["comment"].encode("utf-8")) > 9000:
        raise HTTPException(status_code=422, detail="번역 가능한 댓글 길이를 초과했습니다.")
    cache_key = ("feedback_translation", member_id, body.feedback_id)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    try:
        result = {"id": row["id"], **(await asyncio.to_thread(_translate, row["comment"]))}
        if not get_settings().debug:
            dashboard_cache.put(cache_key, result, generation)
        return result
    except Exception:
        raise HTTPException(status_code=503, detail="현재 번역 서비스를 사용할 수 없습니다.") from None


@router.get("/members/{member_id}")
async def member_detail(
    member_id: int,
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    cache_key = ("member", member_id)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    member = (await db.execute(text("""
        SELECT m.id, m.nickname, m.status, m.created_at, m.preferred_locale,
               coalesce(c.paid_credit, 0) AS paid_credit,
               coalesce(c.free_credit, 0) AS free_credit,
               coalesce(c.total_credit, 0) AS total_credit
          FROM member m LEFT JOIN user_credit c ON c.party_id = m.id
         WHERE m.id = :member_id
    """), {"member_id": member_id})).mappings().first()
    if member is None:
        raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
    result = dict(member)
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result


_EVENTS = {
    "credits": """
        SELECT id, created_at, transaction_type, change_amount, paid_amount,
               free_amount, paid_balance_after, free_balance_after,
               reason, reference_type, reference_id
          FROM credit_history
         WHERE party_id = :member_id AND created_at >= :start_ts
           AND created_at < :end_ts {cursor}
         ORDER BY id DESC LIMIT :limit
    """,
    "payments": """
        SELECT id, created_at, approved_at, cancelled_at, status, provider,
               order_no, currency, amount::text AS amount, cancelled_amount,
               granted_paid_credit, granted_bonus_credit, store_environment,
               store_product_id, result_code, result_msg
          FROM payment
         WHERE party_id = :member_id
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
        WITH recent AS MATERIALIZED (
            SELECT h.id, h.created_at, r.character_id
              FROM chatting_room r
              CROSS JOIN LATERAL (
                  SELECT h.id, h.created_at
                    FROM chatting_history h
                   WHERE h.chatting_room_id = r.id
                     AND h.created_at >= :start_ts AND h.created_at < :end_ts
                     AND h.message_type = 'text' AND h.content IS NOT NULL
                     AND btrim(h.content) <> '' {cursor}
                   ORDER BY h.created_at DESC, h.id DESC
                   LIMIT :limit
              ) h
             WHERE r.member_id = :member_id
             ORDER BY h.created_at DESC, h.id DESC LIMIT :limit
        )
        SELECT h.id, h.created_at, h.occurred_at, h.chatting_room_id,
               h.video_chatting_id, recent.character_id, h.sender_type,
               h.message_type, h.content
          FROM recent JOIN chatting_history h ON h.id = recent.id
         ORDER BY h.created_at DESC, h.id DESC LIMIT :limit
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
        SELECT f.id, f.created_at, f.rating, f.comment, f.platform, f.locale, f.granted,
               reward.id AS reward_credit_id, reward.change_amount AS reward_credit_amount,
               reward.created_at AS reward_credit_at
          FROM member_feedback f
          LEFT JOIN LATERAL (
              SELECT h.id, h.change_amount, h.created_at
                FROM credit_history h
               WHERE h.party_id = f.member_id AND h.reference_type = 'member_feedback'
                 AND h.reference_id = f.id
               ORDER BY h.id DESC LIMIT 1
          ) reward ON true
         WHERE f.member_id = :member_id AND f.created_at >= :start_ts
           AND f.created_at < :end_ts {cursor}
         ORDER BY f.id DESC LIMIT :limit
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
    before_created_at: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    start: date = Query(DEFAULT_START),
    end: date | None = Query(None),
    db: AsyncSession = Depends(get_reporting_db),
):
    if member_id < 1 or kind not in _EVENTS:
        raise HTTPException(status_code=404, detail="기록을 찾을 수 없습니다.")
    if kind == "messages" and (before_id is None) != (before_created_at is None):
        raise HTTPException(status_code=422, detail="대화 페이지 커서가 올바르지 않습니다.")
    if kind == "messages":
        cursor = "AND (h.created_at, h.id) < (:before_created_at, :before_id)" if before_id is not None else ""
    else:
        column = "f.id" if kind == "feedback" else "id"
        cursor = f"AND {column} < :before_id" if before_id is not None else ""
    sql = _EVENTS[kind].format(cursor=cursor)
    start_ts, end_ts = _window(start, end or datetime.now(ZoneInfo("Asia/Seoul")).date())
    cache_key = ("events", member_id, kind, before_id, before_created_at, limit, start_ts, end_ts)
    if not get_settings().debug:
        cached = dashboard_cache.get(cache_key)
        if cached is not None:
            return cached
    generation = dashboard_cache.generation()
    rows = (await db.execute(text(sql), {
        "member_id": member_id, "before_id": before_id, "limit": limit + 1,
        "before_created_at": before_created_at,
        "start_ts": start_ts, "end_ts": end_ts,
    })).mappings().all()
    result = _page(rows, limit)
    if kind == "messages":
        result["next_before_created_at"] = (
            result["items"][-1]["created_at"] if result["next_before_id"] is not None else None
        )
    if not get_settings().debug:
        dashboard_cache.put(cache_key, result, generation)
    return result

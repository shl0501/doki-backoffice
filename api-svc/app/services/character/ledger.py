"""캐릭터 원장 CRUD — 백오피스 전용. 페르소나 본문은 chat-svc 소유라 여기 없다."""
from __future__ import annotations

import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter
from app.models.media.voice import Voice

logger = logging.getLogger("dokilabs.admin")

#: "값을 안 줬다"와 "None으로 지워라"를 구분하는 sentinel.
UNSET: object = object()

_MUTABLE_FIELDS = (
    "name", "handle", "gender", "age", "description", "job",
    "height", "hobby", "likes", "tmi", "chat_character_id", "voice_id",
    "is_active",
)


async def list_characters(db: AsyncSession) -> list[Character]:
    rows = await db.scalars(select(Character).order_by(Character.id))
    return list(rows)


def character_for_update_statement(character_id: int):
    return select(Character).where(Character.id == character_id).with_for_update()


async def get_character_for_update(
    db: AsyncSession, character_id: int
) -> Character | None:
    return await db.scalar(character_for_update_statement(character_id))


async def create_character(
    db: AsyncSession, *, name: str, handle: str, voice_id: int | None = None, **fields
) -> Character:
    """원장에 행을 만든다. voice가 없으면 placeholder를 같이 만든다(시드 SQL과 같은 패턴)."""
    if voice_id is None:
        voice = Voice(description=f"{handle} default voice")
        db.add(voice)
        await db.flush()
        voice_id = voice.id
    row = Character(name=name, handle=handle, voice_id=voice_id, **fields)
    db.add(row)
    await db.flush()
    for number in (1, 2, 3):
        db.add(CharacterChapter(character_id=row.id, number=number))
    await db.flush()
    logger.info("admin character created | id=%s handle=%s", row.id, handle)
    return row


async def update_character(db: AsyncSession, character_id: int, **fields) -> Character | None:
    row = await db.get(Character, character_id)
    if row is None:
        return None
    for key in _MUTABLE_FIELDS:
        value = fields.get(key, UNSET)
        if value is not UNSET:
            setattr(row, key, value)
    await db.flush()
    logger.info("admin character updated | id=%s", character_id)
    return row


async def fetch_catalog(slug: str) -> tuple[bool | None, dict | None]:
    """Return the publication verdict and catalog body in one request."""
    settings = get_settings()
    base = (settings.chat_svc_base_url or "").strip()
    if not base:
        logger.warning("admin slug verify skipped (chat-svc 미설정) | slug=%s", slug)
        return None, None
    headers = {
        "X-User-Id": "admin-slug-check",
        "X-RQC-Internal-Token": settings.chat_svc_internal_token,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_timeout_seconds) as client:
            res = await client.get(f"{base.rstrip('/')}/v1/characters/{slug}", headers=headers)
        if res.status_code == 200:
            try:
                body = res.json()
            except ValueError:
                logger.warning("admin slug verify unparsable body | slug=%s", slug)
                return None, None
            if not isinstance(body, dict):
                return None, None
            return True, body
        if res.status_code == 404:
            return False, None
        logger.warning(
            "admin slug verify inconclusive | slug=%s status=%s",
            slug,
            res.status_code,
        )
        return None, None
    except Exception:  # noqa: BLE001 — 검증 실패는 저장 차단이 아니라 경고
        logger.warning("admin slug verify failed | slug=%s", slug, exc_info=True)
        return None, None


async def verify_chat_slug(slug: str) -> bool | None:
    verdict, _ = await fetch_catalog(slug)
    return verdict

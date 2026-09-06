"""캐릭터 원장 CRUD — 백오피스 전용. 페르소나 본문은 chat-svc 소유라 여기 없다."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_chapter import (
    ChapterEntryStage,
    ChapterMode,
    CharacterChapter,
)
from app.models.media.voice import Voice
from app.services.character import availability as availability_service

logger = logging.getLogger("dokilabs.admin")

_LIST_CATALOG_MAX_CONCURRENCY = 8

#: "값을 안 줬다"와 "None으로 지워라"를 구분하는 sentinel.
UNSET: object = object()

_MUTABLE_FIELDS = (
    "name", "handle", "gender", "age", "description", "job",
    "height", "hobby", "likes", "tmi", "voice_id", "is_active", "chat_enabled",
)

DEFAULT_CHAPTER_SLOTS = (
    (1, ChapterMode.CHAPTER, ChapterEntryStage.STRANGER),
    (2, ChapterMode.CHAPTER, ChapterEntryStage.ACQUAINTANCE),
    (3, ChapterMode.CHAPTER, ChapterEntryStage.FLIRTING),
    (4, ChapterMode.FREE_CHAT, ChapterEntryStage.DATING),
)


@dataclass(frozen=True)
class CharacterAuthoringLedger:
    """The platform-owned character identity and its ordered authoring slots."""

    platform_character_id: int
    character_uid: UUID
    is_active: bool
    chat_enabled: bool
    chat_ready: bool
    chapter_slots: list[CharacterChapter]


class CatalogNotFoundError(Exception):
    """The requested ledger UID is not published by chat-svc."""


class CatalogUnavailableError(Exception):
    """The chat-svc catalog cannot be checked reliably."""


async def list_characters(db: AsyncSession) -> list[Character]:
    rows = await db.scalars(select(Character).order_by(Character.id))
    return list(rows)


async def current_chat_ready(
    character: Character, slots: Sequence[CharacterChapter]
) -> bool:
    """Read and compare the current catalog; unavailable/unverified means false."""
    if not availability_service.is_chat_ready(slots):
        return False
    try:
        catalog = await fetch_catalog(character.character_uid)
    except (CatalogNotFoundError, CatalogUnavailableError):
        return False
    return availability_service.is_current_catalog_ready(
        character.character_uid, slots, catalog
    )


async def current_chat_readiness_for_list(
    inputs: Sequence[tuple[Character, Sequence[CharacterChapter]]],
) -> list[bool]:
    """Bound list diagnostics to one catalog-timeout window and a small worker pool."""
    results = [False] * len(inputs)
    work = iter(enumerate(inputs))

    async def worker() -> None:
        for index, (character, slots) in work:
            results[index] = await current_chat_ready(character, slots)

    workers = [
        asyncio.create_task(worker())
        for _ in range(min(len(inputs), _LIST_CATALOG_MAX_CONCURRENCY))
    ]
    if not workers:
        return results

    try:
        await asyncio.wait(
            workers,
            timeout=max(0.0, get_settings().chat_svc_timeout_seconds),
        )
    finally:
        for task in workers:
            if not task.done():
                task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    for task in workers:
        if not task.cancelled():
            task.result()
    return results


async def get_authoring_ledger(
    db: AsyncSession, character_id: int
) -> CharacterAuthoringLedger | None:
    """Return the authoritative identity and all ordered slots for a character."""
    character = await db.get(Character, character_id)
    if character is None:
        return None
    slots = list(
        await db.scalars(
            select(CharacterChapter)
            .where(CharacterChapter.character_id == character_id)
            .order_by(CharacterChapter.number)
        )
    )
    return CharacterAuthoringLedger(
        platform_character_id=character.id,
        character_uid=character.character_uid,
        is_active=character.is_active,
        chat_enabled=character.chat_enabled,
        chat_ready=await current_chat_ready(character, slots),
        chapter_slots=slots,
    )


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
    for number, mode, entry_stage in DEFAULT_CHAPTER_SLOTS:
        db.add(
            CharacterChapter(
                character_id=row.id,
                number=number,
                mode=mode,
                entry_stage=entry_stage,
                turn_limit=10 if mode == ChapterMode.CHAPTER else None,
            )
        )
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


async def fetch_catalog(character_uid: UUID) -> dict:
    """Fetch one catalog by canonical UID without aliases or fallback requests."""
    settings = get_settings()
    base = (settings.chat_svc_base_url or "").strip()
    token = (settings.chat_svc_internal_token or "").strip()
    if not base or not token:
        logger.warning(
            "admin catalog fetch unavailable (chat-svc configuration missing) | "
            "character_uid=%s",
            character_uid,
        )
        raise CatalogUnavailableError("chat-svc catalog configuration is incomplete")
    headers = {
        "X-User-Id": "admin-catalog-check",
        "X-RQC-Internal-Token": token,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_timeout_seconds) as client:
            response = await client.get(
                f"{base.rstrip('/')}/v1/characters/{character_uid}",
                headers=headers,
            )
    except httpx.HTTPError as error:
        logger.warning(
            "admin catalog fetch failed | character_uid=%s",
            character_uid,
            exc_info=True,
        )
        raise CatalogUnavailableError("chat-svc catalog request failed") from error
    if response.status_code == 404:
        raise CatalogNotFoundError(str(character_uid))
    if response.status_code != 200:
        logger.warning(
            "admin catalog fetch failed | character_uid=%s status=%s",
            character_uid,
            response.status_code,
        )
        raise CatalogUnavailableError(
            f"chat-svc catalog returned {response.status_code}"
        )
    try:
        body = response.json()
    except ValueError as error:
        raise CatalogUnavailableError("chat-svc catalog body is not JSON") from error
    if not isinstance(body, dict):
        raise CatalogUnavailableError("chat-svc catalog body is not an object")
    return body

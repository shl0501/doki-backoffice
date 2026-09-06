"""캐릭터가 지금 내보낼 준비가 됐는가.

통화와 채팅 제공 여부는 각각 `character.call_enabled`, `character.chat_enabled` 값으로
결정한다. `is_chat_ready` 는 제공 여부를 대신 정하지 않고, 가장 최근 catalog가 원장의
UID 슬롯에 동기화됐으며 각 리비전의 필수 내용이 완전한지만 진단한다. 챕터 수·단계·모드
배열은 chat-svc가 소유하는 저작 내용이므로 여기서 고정하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Character
from app.models.character.character_chapter import CharacterChapter
from app.services.character import chapter_sync


def is_chat_ready(chapters: Sequence[CharacterChapter]) -> bool:
    """Return whether a non-empty current catalog copy has complete revisions."""
    if not chapters:
        return False
    return all(
        row.chapter_uid is not None
        and isinstance(row.title, str)
        and bool(row.title.strip())
        and isinstance(row.goal, str)
        and bool(row.goal.strip())
        and isinstance(row.chat_chapter_revision, str)
        and bool(row.chat_chapter_revision.strip())
        and row.synced_at is not None
        for row in chapters
    )


def is_current_catalog_ready(
    character_uid: str | UUID,
    chapters: Sequence[CharacterChapter],
    catalog: dict,
) -> bool:
    """Check the fetched catalog against the persisted copy without writing it."""
    if not is_chat_ready(chapters):
        return False
    try:
        parsed = chapter_sync.parse_chapters(catalog)
        by_uid = chapter_sync.validate_catalog_slots(
            character_uid, chapters, parsed
        )
    except (chapter_sync.ChapterSyncError, TypeError, ValueError):
        return False
    return all(
        (
            by_uid[current.chapter_uid].title,
            by_uid[current.chapter_uid].goal,
            by_uid[current.chapter_uid].turn_limit,
            by_uid[current.chapter_uid].chat_chapter_revision,
        )
        == (
            current.title,
            current.goal,
            current.turn_limit,
            current.chat_chapter_revision,
        )
        for current in parsed.chapters
    )


async def call_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.call_enabled).where(Character.id == character_id)
    )
    return bool(enabled)


async def chat_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 채팅을 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.chat_enabled).where(Character.id == character_id)
    )
    return bool(enabled)

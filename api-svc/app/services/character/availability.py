"""캐릭터가 지금 내보낼 준비가 됐는가.

`character.call_enabled` 하나만 본다. 자동 판정(영상이 있으면 켠다)이 아닌 이유는
"영상이 있다"와 "내보낼 준비가 됐다"가 다르기 때문이다 — 유이는 1단계 세트가
온전한데도 대화 콘텐츠가 없어 관계가 오르지 않으므로 막아야 한다.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Character
from app.models.character.character_chapter import CharacterChapter


def is_chat_ready(chapters: Sequence[CharacterChapter]) -> bool:
    """Return whether the complete chapter and free-chat ledger is synchronized."""
    ordered = sorted(chapters, key=lambda row: row.number)
    if [row.number for row in ordered] != list(range(1, len(ordered) + 1)):
        return False

    main, free = ordered[:3], ordered[3:]
    expected_main = [
        (1, "CHAPTER", "STRANGER"),
        (2, "CHAPTER", "ACQUAINTANCE"),
        (3, "CHAPTER", "FLIRTING"),
    ]
    if [(row.number, row.mode, row.entry_stage) for row in main] != expected_main:
        return False
    if not free or any(
        row.mode != "FREE_CHAT"
        or row.entry_stage != "DATING"
        or row.turn_limit is not None
        for row in free
    ):
        return False

    common_complete = all(
        isinstance(row.title, str)
        and bool(row.title.strip())
        and isinstance(row.goal, str)
        and bool(row.goal.strip())
        and isinstance(row.chat_chapter_revision, str)
        and bool(row.chat_chapter_revision.strip())
        and row.synced_at is not None
        for row in ordered
    )
    return common_complete and all(
        isinstance(row.turn_limit, int)
        and not isinstance(row.turn_limit, bool)
        and row.turn_limit > 0
        for row in main
    )


async def call_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.call_enabled).where(Character.id == character_id)
    )
    return bool(enabled)

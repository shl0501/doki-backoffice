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
from app.models.character.character_chapter import (
    ChapterEntryStage,
    ChapterMode,
    CharacterChapter,
)


_CHAPTER_STAGES = (
    ChapterEntryStage.STRANGER,
    ChapterEntryStage.ACQUAINTANCE,
    ChapterEntryStage.FLIRTING,
)


def _present(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_chat_ready(chapters: Sequence[CharacterChapter]) -> bool:
    """Return whether the complete CHAPTER/FREE_CHAT ledger is synchronized."""
    ordered = sorted(chapters, key=lambda row: row.number)
    if len(ordered) < 4:
        return False
    if [row.number for row in ordered] != list(range(1, len(ordered) + 1)):
        return False
    if len({row.chapter_uid for row in ordered}) != len(ordered):
        return False
    if len({(row.character_id, row.number) for row in ordered}) != len(ordered):
        return False
    for row, entry_stage in zip(ordered[:3], _CHAPTER_STAGES, strict=True):
        if (
            row.mode != ChapterMode.CHAPTER
            or row.entry_stage != entry_stage
            or not isinstance(row.turn_limit, int)
            or isinstance(row.turn_limit, bool)
            or row.turn_limit < 1
        ):
            return False
    if any(
        row.mode != ChapterMode.FREE_CHAT
        or row.entry_stage != ChapterEntryStage.DATING
        or row.turn_limit is not None
        for row in ordered[3:]
    ):
        return False
    return all(
        _present(row.title)
        and _present(row.goal)
        and _present(row.chat_chapter_revision)
        and row.synced_at is not None
        for row in ordered
    )


async def call_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.call_enabled).where(Character.id == character_id)
    )
    return bool(enabled)

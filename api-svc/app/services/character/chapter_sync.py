"""Validate and copy the chat-svc chapter catalog into ledger-owned slots."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_chapter import CharacterChapter

logger = logging.getLogger("dokilabs.admin")
EXPECTED_ENTRY_STAGE = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class ChapterSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedChapter:
    number: int
    chapter_uid: str
    chat_chapter_id: str
    title: str
    goal: str
    turn_limit: int
    chat_chapter_revision: str | None


@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: str
    chapters: list[ParsedChapter]


@dataclass(frozen=True)
class SyncResult:
    synced: int
    synced_at: datetime
    chapters: list[CharacterChapter]


def _invalid(message: str) -> ChapterSyncError:
    return ChapterSyncError("stage_mismatch", message)


def _uid(raw: object, label: str) -> str:
    if not isinstance(raw, str) or not _UUID_RE.match(raw):
        raise ChapterSyncError("uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}")
    return raw


def _one(raw: object) -> ParsedChapter:
    if not isinstance(raw, dict):
        raise _invalid("챕터 항목이 객체가 아닙니다.")
    number = raw.get("number")
    if not isinstance(number, int) or isinstance(number, bool):
        raise _invalid(f"챕터 number가 정수가 아닙니다: {number!r}")
    expected = EXPECTED_ENTRY_STAGE.get(number)
    if expected is None:
        raise _invalid(f"챕터 number는 1~3이어야 합니다: {number}")
    entry_stage = raw.get("entryStage")
    if entry_stage != expected:
        raise _invalid(f"{number}번 챕터의 entryStage가 {expected}가 아닙니다: {entry_stage!r}")
    chapter_id = raw.get("chapterId")
    title = raw.get("title")
    goal = raw.get("goal")
    for name, value in (("chapterId", chapter_id), ("title", title), ("goal", goal)):
        if not isinstance(value, str) or not value.strip():
            raise _invalid(f"{number}번 챕터의 {name}가 비어 있습니다.")
    for name, value in (("chapterId", chapter_id), ("title", title)):
        if len(value) > 200:
            raise _invalid(f"{number}번 챕터의 {name}가 200자를 초과합니다.")
    turn_limit = raw.get("turnLimit")
    if (
        not isinstance(turn_limit, int)
        or isinstance(turn_limit, bool)
        or not 1 <= turn_limit <= 32767
    ):
        raise _invalid(
            f"{number}번 챕터의 turnLimit이 1~32767 정수가 아닙니다: {turn_limit!r}"
        )
    revision = raw.get("chapterRevision")
    if revision is not None and not isinstance(revision, str):
        raise _invalid(f"{number}번 챕터의 chapterRevision이 문자열이 아닙니다.")
    if revision is not None and len(revision) > 200:
        raise _invalid(f"{number}번 챕터의 chapterRevision이 200자를 초과합니다.")
    return ParsedChapter(
        number=number,
        chapter_uid=_uid(raw.get("chapterUid"), f"{number}번 챕터 chapterUid"),
        chat_chapter_id=chapter_id,
        title=title,
        goal=goal,
        turn_limit=turn_limit,
        chat_chapter_revision=revision,
    )


def parse_chapters(payload: dict) -> ParsedCatalog:
    raw_payload = payload if isinstance(payload, dict) else {}
    character_uid = _uid(raw_payload.get("characterUid"), "characterUid")
    raw_chapters = raw_payload.get("chapters")
    if not isinstance(raw_chapters, list) or not raw_chapters:
        raise ChapterSyncError("empty", "chat-svc 카탈로그에 챕터가 없습니다.")
    parsed = sorted((_one(raw) for raw in raw_chapters), key=lambda row: row.number)
    numbers = [row.number for row in parsed]
    if len(set(numbers)) != len(numbers):
        raise _invalid(f"챕터 number가 중복됩니다: {numbers}")
    if len(parsed) != 3:
        raise ChapterSyncError("uid_mismatch", f"원장 슬롯과 대조할 챕터가 3개가 아닙니다: {len(parsed)}개")
    chapter_ids = [row.chat_chapter_id for row in parsed]
    if len(set(chapter_ids)) != len(chapter_ids):
        raise _invalid(f"챕터 chapterId가 중복됩니다: {chapter_ids}")
    return ParsedCatalog(character_uid=character_uid, chapters=parsed)


async def list_chapters(db: AsyncSession, character_id: int) -> list[CharacterChapter]:
    rows = await db.scalars(
        select(CharacterChapter)
        .where(CharacterChapter.character_id == character_id)
        .order_by(CharacterChapter.number)
    )
    return list(rows)


async def apply_chapters(
    db: AsyncSession, character_id: int, character_uid: str, parsed: ParsedCatalog
) -> SyncResult:
    if parsed.character_uid != character_uid:
        raise ChapterSyncError("uid_mismatch", "카탈로그 characterUid가 원장 characterUid와 일치하지 않습니다.")
    slots = await list_chapters(db, character_id)
    if len(slots) != 3:
        raise ChapterSyncError("uid_mismatch", f"원장의 챕터 슬롯이 3개가 아닙니다: {len(slots)}개")
    by_number = {slot.number: slot for slot in slots}
    for chapter in parsed.chapters:
        slot = by_number.get(chapter.number)
        if slot is None or str(slot.chapter_uid) != chapter.chapter_uid:
            raise ChapterSyncError("uid_mismatch", f"{chapter.number}번 챕터 UID가 원장 슬롯과 일치하지 않습니다.")
    synced_at = datetime.now(timezone.utc)
    for chapter in parsed.chapters:
        row = by_number[chapter.number]
        row.chat_chapter_id = chapter.chat_chapter_id
        row.title = chapter.title
        row.goal = chapter.goal
        row.turn_limit = chapter.turn_limit
        row.chat_chapter_revision = chapter.chat_chapter_revision
        row.synced_at = synced_at
    await db.flush()
    logger.info("character chapters synced | character_id=%s synced=3", character_id)
    return SyncResult(synced=3, synced_at=synced_at, chapters=slots)

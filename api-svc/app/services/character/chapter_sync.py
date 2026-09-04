"""Validate and copy a UID-addressed chat-svc catalog into ledger slots."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_chapter import (
    ChapterEntryStage,
    ChapterMode,
    CharacterChapter,
)

logger = logging.getLogger("dokilabs.admin")
EXPECTED_ENTRY_STAGE = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}


class ChapterSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedChapter:
    number: int
    chapter_uid: UUID
    chapter_slug: str | None
    title: str
    goal: str
    turn_limit: int | None
    chat_chapter_revision: str | None
    mode: str
    entry_stage: str


@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: UUID
    chapters: list[ParsedChapter]


@dataclass(frozen=True)
class SyncResult:
    synced: int
    synced_at: datetime
    chapters: list[CharacterChapter]


def _invalid(message: str) -> ChapterSyncError:
    return ChapterSyncError("stage_mismatch", message)


def _uid(raw: object, label: str) -> UUID:
    if not isinstance(raw, str):
        raise ChapterSyncError("uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}")
    try:
        value = UUID(raw)
    except ValueError as error:
        raise ChapterSyncError(
            "uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}"
        ) from error
    if str(value) != raw:
        raise ChapterSyncError(
            "uid_mismatch", f"{label}가 정규 UUID 문자열이 아닙니다: {raw!r}"
        )
    return value


def _one(raw: object) -> ParsedChapter:
    if not isinstance(raw, dict):
        raise _invalid("챕터 항목이 객체가 아닙니다.")
    number = raw.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 number는 양의 정수여야 합니다: {number!r}"
        )
    free_chat = number >= 4
    expected_mode = ChapterMode.FREE_CHAT if free_chat else ChapterMode.CHAPTER
    expected_stage = (
        ChapterEntryStage.DATING if free_chat else EXPECTED_ENTRY_STAGE[number]
    )
    mode = raw.get("mode")
    if mode != expected_mode:
        raise _invalid(
            f"{number}번 챕터의 mode가 {expected_mode}가 아닙니다: {mode!r}"
        )
    entry_stage = raw.get("entryStage")
    if entry_stage != expected_stage:
        raise _invalid(
            f"{number}번 챕터의 entryStage가 {expected_stage}가 아닙니다: "
            f"{entry_stage!r}"
        )
    chapter_slug = raw.get("chapterSlug")
    if chapter_slug is not None and not isinstance(chapter_slug, str):
        raise _invalid(f"{number}번 챕터의 chapterSlug가 문자열이 아닙니다.")
    title = raw.get("title")
    goal = raw.get("goal")
    for name, value in (("title", title), ("goal", goal)):
        if not isinstance(value, str) or not value.strip():
            raise _invalid(f"{number}번 챕터의 {name}가 비어 있습니다.")
    if len(title) > 200:
        raise _invalid(f"{number}번 챕터의 title이 200자를 초과합니다.")
    turn_limit = raw.get("turnLimit")
    if free_chat and turn_limit is not None:
        raise _invalid(f"{number}번 FREE_CHAT의 turnLimit은 null이어야 합니다.")
    if not free_chat and (
        not isinstance(turn_limit, int)
        or isinstance(turn_limit, bool)
        or not 1 <= turn_limit <= 32767
    ):
        raise _invalid(
            f"{number}번 챕터의 turnLimit이 1~32767 정수가 아닙니다: "
            f"{turn_limit!r}"
        )
    revision = raw.get("chapterRevision")
    if revision is not None and not isinstance(revision, str):
        raise _invalid(f"{number}번 챕터의 chapterRevision이 문자열이 아닙니다.")
    if revision is not None and len(revision) > 200:
        raise _invalid(
            f"{number}번 챕터의 chapterRevision이 200자를 초과합니다."
        )
    return ParsedChapter(
        number=number,
        chapter_uid=_uid(raw.get("chapterUid"), f"{number}번 챕터 chapterUid"),
        chapter_slug=chapter_slug,
        title=title,
        goal=goal,
        turn_limit=turn_limit,
        chat_chapter_revision=revision,
        mode=mode,
        entry_stage=entry_stage,
    )


def parse_chapters(payload: dict) -> ParsedCatalog:
    raw_payload = payload if isinstance(payload, dict) else {}
    character_uid = _uid(raw_payload.get("characterUid"), "characterUid")
    raw_chapters = raw_payload.get("chapters")
    if not isinstance(raw_chapters, list):
        raise ChapterSyncError("uid_mismatch", "chat-svc 챕터 목록이 없습니다.")
    parsed = [_one(raw) for raw in raw_chapters]
    if len(parsed) < 4:
        raise ChapterSyncError(
            "uid_mismatch",
            f"원장 슬롯과 대조할 챕터가 4개 이상이 아닙니다: {len(parsed)}개",
        )
    numbers = [chapter.number for chapter in parsed]
    expected_numbers = list(range(1, len(parsed) + 1))
    if numbers != expected_numbers:
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 number가 원장 슬롯과 일치하지 않습니다: {numbers}"
        )
    chapter_uids = [chapter.chapter_uid for chapter in parsed]
    if len(set(chapter_uids)) != len(parsed):
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 UID가 중복됩니다: {chapter_uids}"
        )
    return ParsedCatalog(character_uid=character_uid, chapters=parsed)


async def list_chapters(
    db: AsyncSession, character_id: int
) -> list[CharacterChapter]:
    rows = await db.scalars(
        select(CharacterChapter)
        .where(CharacterChapter.character_id == character_id)
        .order_by(CharacterChapter.number)
    )
    return list(rows)


async def apply_chapters(
    db: AsyncSession,
    character_id: int,
    character_uid: str | UUID,
    parsed: ParsedCatalog,
) -> SyncResult:
    ledger_character_uid = (
        character_uid if isinstance(character_uid, UUID) else UUID(character_uid)
    )
    if parsed.character_uid != ledger_character_uid:
        raise ChapterSyncError(
            "uid_mismatch",
            "카탈로그 characterUid가 원장 characterUid와 일치하지 않습니다.",
        )
    slots = await list_chapters(db, character_id)
    expected_numbers = list(range(1, len(slots) + 1))
    if [slot.number for slot in slots] != expected_numbers:
        raise ChapterSyncError(
            "uid_mismatch",
            "원장의 챕터 번호가 연속되지 않습니다.",
        )
    if len(slots) != len(parsed.chapters):
        raise ChapterSyncError(
            "uid_mismatch", "catalog와 원장 챕터 수가 다릅니다."
        )
    by_uid = {slot.chapter_uid: slot for slot in slots}
    if len(by_uid) != len(slots):
        raise ChapterSyncError("uid_mismatch", "원장의 챕터 UID가 중복됩니다.")
    for chapter in parsed.chapters:
        slot = by_uid.get(chapter.chapter_uid)
        if slot is None:
            raise ChapterSyncError(
                "uid_mismatch",
                f"{chapter.number}번 챕터 UID가 원장 슬롯에 없습니다.",
            )
        if (
            slot.number != chapter.number
            or slot.mode != chapter.mode
            or slot.entry_stage != chapter.entry_stage
        ):
            raise ChapterSyncError(
                "uid_mismatch",
                "원장 챕터 정체성이 일치하지 않습니다.",
            )

    synced_at = datetime.now(timezone.utc)
    for chapter in parsed.chapters:
        row = by_uid[chapter.chapter_uid]
        row.chapter_slug = chapter.chapter_slug
        row.title = chapter.title
        row.goal = chapter.goal
        row.turn_limit = chapter.turn_limit
        row.chat_chapter_revision = chapter.chat_chapter_revision
        row.synced_at = synced_at
    await db.flush()
    logger.info(
        "character chapters synced | character_id=%s synced=%s",
        character_id,
        len(slots),
    )
    return SyncResult(synced=len(slots), synced_at=synced_at, chapters=slots)


async def sync_character_chapters(
    db: AsyncSession, character: Character, catalog: dict
) -> list[CharacterChapter]:
    """Validate every ledger identity before mutating, then flush all slots."""
    parsed = parse_chapters(catalog)
    result = await apply_chapters(
        db, character.id, character.character_uid, parsed
    )
    return result.chapters

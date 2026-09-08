"""Validate and copy a UID-addressed chat-svc catalog into ledger slots."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_stage import (
    EntryRelationshipStage,
    StageMode,
    CharacterStage,
)

logger = logging.getLogger("dokilabs.admin")


class StageSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedStage:
    stage_no: int
    stage_uid: UUID
    stage_slug: str | None
    title: str
    goal: str
    turn_limit: int | None
    chat_content_revision: str
    mode: str
    entry_relationship_stage: str


@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: UUID
    stages: list[ParsedStage]


@dataclass(frozen=True)
class SyncResult:
    synced: int
    synced_at: datetime
    stages: list[CharacterStage]


def _invalid(message: str) -> StageSyncError:
    return StageSyncError("stage_mismatch", message)


def _uid(raw: object, label: str) -> UUID:
    if not isinstance(raw, str):
        raise StageSyncError("uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}")
    try:
        value = UUID(raw)
    except ValueError as error:
        raise StageSyncError(
            "uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}"
        ) from error
    if str(value) != raw:
        raise StageSyncError(
            "uid_mismatch", f"{label}가 정규 UUID 문자열이 아닙니다: {raw!r}"
        )
    return value


def _one(raw: object) -> ParsedStage:
    if not isinstance(raw, dict):
        raise _invalid("챕터 항목이 객체가 아닙니다.")
    number = raw.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise StageSyncError(
            "uid_mismatch", f"챕터 number는 양의 정수여야 합니다: {number!r}"
        )
    # 편성은 chat-svc 가 발행한 콘텐츠다 — 번호가 몇 번이면 어느 단계라는 표를 여기서
    # 다시 강제하지 않는다. 우리가 보는 것은 **자유 통화의 판별자는 `turnLimit` 부재
    # 하나**(ADR-0017 Must Preserve)이고 `mode` 가 그것과 어긋나지 않는지뿐이다.
    turn_limit = raw.get("turnLimit")
    free_chat = turn_limit is None
    expected_mode = StageMode.FREE_CHAT if free_chat else StageMode.MISSION
    mode = {"CHAPTER": StageMode.MISSION, "FREE_CHAT": StageMode.FREE_CHAT}.get(raw.get("mode"))
    if mode != expected_mode:
        raise _invalid(
            f"{number}번 챕터의 mode가 turnLimit 과 어긋납니다: "
            f"mode={mode!r}, turnLimit={turn_limit!r}"
        )
    entry_relationship_stage = raw.get("entryStage")
    known_stages = {
        EntryRelationshipStage.STRANGER,
        EntryRelationshipStage.ACQUAINTANCE,
        EntryRelationshipStage.FLIRTING,
        EntryRelationshipStage.DATING,
    }
    if entry_relationship_stage not in known_stages:
        raise _invalid(
            f"{number}번 챕터의 entryStage를 알 수 없습니다: {entry_relationship_stage!r}"
        )
    stage_slug = raw.get("chapterSlug")
    if stage_slug is not None and not isinstance(stage_slug, str):
        raise _invalid(f"{number}번 챕터의 chapterSlug가 문자열이 아닙니다.")
    title = raw.get("title")
    goal = raw.get("goal")
    for name, value in (("title", title), ("goal", goal)):
        if not isinstance(value, str) or not value.strip():
            raise _invalid(f"{number}번 챕터의 {name}가 비어 있습니다.")
    if len(title) > 200:
        raise _invalid(f"{number}번 챕터의 title이 200자를 초과합니다.")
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
    if not isinstance(revision, str) or not revision.strip():
        raise _invalid(f"{number}번 챕터의 chapterRevision이 비어 있습니다.")
    if len(revision) > 200:
        raise _invalid(
            f"{number}번 챕터의 chapterRevision이 200자를 초과합니다."
        )
    return ParsedStage(
        stage_no=number,
        stage_uid=_uid(raw.get("chapterUid"), f"{number}번 챕터 chapterUid"),
        stage_slug=stage_slug,
        title=title,
        goal=goal,
        turn_limit=turn_limit,
        chat_content_revision=revision,
        mode=mode,
        entry_relationship_stage=entry_relationship_stage,
    )


def parse_stages(payload: dict) -> ParsedCatalog:
    raw_payload = payload if isinstance(payload, dict) else {}
    character_uid = _uid(raw_payload.get("characterUid"), "characterUid")
    raw_chapters = raw_payload.get("chapters")
    if not isinstance(raw_chapters, list):
        raise StageSyncError("uid_mismatch", "chat-svc 챕터 목록이 없습니다.")
    parsed = [_one(raw) for raw in raw_chapters]
    # 개수는 편성이다 — 캐릭터마다 다를 수 있으므로 비어 있지 않기만 요구한다.
    if not parsed:
        raise StageSyncError(
            "uid_mismatch", "원장 슬롯과 대조할 챕터가 없습니다."
        )
    numbers = [chapter.stage_no for chapter in parsed]
    expected_numbers = list(range(1, len(parsed) + 1))
    if numbers != expected_numbers:
        raise StageSyncError(
            "uid_mismatch", f"챕터 number가 원장 슬롯과 일치하지 않습니다: {numbers}"
        )
    stage_uids = [chapter.stage_uid for chapter in parsed]
    if len(set(stage_uids)) != len(parsed):
        raise StageSyncError(
            "uid_mismatch", f"챕터 UID가 중복됩니다: {stage_uids}"
        )
    return ParsedCatalog(character_uid=character_uid, stages=parsed)


async def list_stages(
    db: AsyncSession, character_id: int
) -> list[CharacterStage]:
    rows = await db.scalars(
        select(CharacterStage)
        .where(CharacterStage.character_id == character_id)
        .order_by(CharacterStage.stage_no)
    )
    return list(rows)


def validate_catalog_slots(
    character_uid: str | UUID,
    slots: Sequence[CharacterStage],
    parsed: ParsedCatalog,
) -> dict[UUID, CharacterStage]:
    """Validate current catalog identity/layout without mutating ledger slots."""
    ledger_character_uid = (
        character_uid if isinstance(character_uid, UUID) else UUID(character_uid)
    )
    if parsed.character_uid != ledger_character_uid:
        raise StageSyncError(
            "uid_mismatch",
            "카탈로그 characterUid가 원장 characterUid와 일치하지 않습니다.",
        )
    expected_numbers = list(range(1, len(slots) + 1))
    if [slot.stage_no for slot in slots] != expected_numbers:
        raise StageSyncError(
            "uid_mismatch",
            "원장의 챕터 번호가 연속되지 않습니다.",
        )
    if len(slots) != len(parsed.stages):
        raise StageSyncError(
            "uid_mismatch", "catalog와 원장 챕터 수가 다릅니다."
        )
    by_uid = {slot.stage_uid: slot for slot in slots}
    if len(by_uid) != len(slots):
        raise StageSyncError("uid_mismatch", "원장의 챕터 UID가 중복됩니다.")
    for chapter in parsed.stages:
        slot = by_uid.get(chapter.stage_uid)
        if slot is None:
            raise StageSyncError(
                "uid_mismatch",
                f"{chapter.stage_no}번 챕터 UID가 원장 슬롯에 없습니다.",
            )
        if (
            slot.stage_no != chapter.stage_no
            or slot.mode != chapter.mode
            or slot.entry_relationship_stage != chapter.entry_relationship_stage
        ):
            raise StageSyncError(
                "uid_mismatch",
                "원장 챕터 정체성이 일치하지 않습니다.",
            )
    return by_uid


async def apply_stages(
    db: AsyncSession,
    character_id: int,
    character_uid: str | UUID,
    parsed: ParsedCatalog,
) -> SyncResult:
    slots = await list_stages(db, character_id)
    by_uid = validate_catalog_slots(character_uid, slots, parsed)

    synced_at = datetime.now(timezone.utc)
    for chapter in parsed.stages:
        row = by_uid[chapter.stage_uid]
        row.stage_slug = chapter.stage_slug
        row.title = chapter.title
        row.goal = chapter.goal
        row.turn_limit = chapter.turn_limit
        row.chat_content_revision = chapter.chat_content_revision
        row.synced_at = synced_at
    await db.flush()
    logger.info(
        "character chapters synced | character_id=%s synced=%s",
        character_id,
        len(slots),
    )
    return SyncResult(synced=len(slots), synced_at=synced_at, stages=slots)


async def sync_character_stages(
    db: AsyncSession, character: Character, catalog: dict
) -> list[CharacterStage]:
    """Validate every ledger identity before mutating, then flush all slots."""
    parsed = parse_stages(catalog)
    result = await apply_stages(
        db, character.id, character.character_uid, parsed
    )
    return result.stages

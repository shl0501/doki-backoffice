from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, SmallInteger, String, Text, Uuid, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character


class ChapterMode:
    CHAPTER = "CHAPTER"
    FREE_CHAT = "FREE_CHAT"


class ChapterEntryStage:
    STRANGER = "STRANGER"
    ACQUAINTANCE = "ACQUAINTANCE"
    FLIRTING = "FLIRTING"
    DATING = "DATING"


class CharacterChapter(Base):
    """Ledger-issued chapter identity plus synchronized catalog content."""

    __tablename__ = "character_chapter"
    __table_args__ = (
        UniqueConstraint("character_id", "number", name="uq_character_chapter_number"),
        CheckConstraint("number >= 1", name="ck_character_chapter_number"),
        CheckConstraint("turn_limit IS NULL OR turn_limit >= 1", name="ck_character_chapter_turn_limit"),
        CheckConstraint(
            "mode IN ('CHAPTER', 'FREE_CHAT')",
            name="ck_character_chapter_mode",
        ),
        CheckConstraint(
            "entry_stage IN ('STRANGER', 'ACQUAINTANCE', 'FLIRTING', 'DATING')",
            name="ck_character_chapter_entry_stage",
        ),
        # 열 사이의 규칙은 이것 하나다 — 자유 통화의 판별자는 `turn_limit` 부재이고
        # `mode` 는 그것과 어긋나면 안 된다. 챕터 수·번호와 진입 단계의 짝은 편집
        # 내용이라 스키마가 강제하지 않는다(api-svc `056` 과 같은 제약).
        CheckConstraint(
            "(mode = 'FREE_CHAT') = (turn_limit IS NULL)",
            name="ck_character_chapter_mode_contract",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chapter_uid: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4)
    character_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    entry_stage: Mapped[str] = mapped_column(String(20), nullable=False)
    chapter_slug: Mapped[Optional[str]] = mapped_column(Text)
    title: Mapped[Optional[str]] = mapped_column(String(200))
    goal: Mapped[Optional[str]] = mapped_column(Text)
    turn_limit: Mapped[Optional[int]] = mapped_column(SmallInteger)
    chat_chapter_revision: Mapped[Optional[str]] = mapped_column(String(200))
    synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    character: Mapped["Character"] = relationship(back_populates="chapters")

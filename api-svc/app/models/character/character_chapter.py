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

    ALL = frozenset({CHAPTER, FREE_CHAT})


class ChapterEntryStage:
    STRANGER = "STRANGER"
    ACQUAINTANCE = "ACQUAINTANCE"
    FLIRTING = "FLIRTING"
    DATING = "DATING"

    ALL = frozenset({STRANGER, ACQUAINTANCE, FLIRTING, DATING})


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
        CheckConstraint(
            "(mode = 'CHAPTER' AND number BETWEEN 1 AND 3) OR "
            "(mode = 'FREE_CHAT' AND number >= 4 AND entry_stage = 'DATING' "
            "AND turn_limit IS NULL)",
            name="ck_character_chapter_mode_shape",
        ),
        CheckConstraint(
            "(number <> 1 OR entry_stage = 'STRANGER') AND "
            "(number <> 2 OR entry_stage = 'ACQUAINTANCE') AND "
            "(number <> 3 OR entry_stage = 'FLIRTING')",
            name="ck_character_chapter_number_entry_stage",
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

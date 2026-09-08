from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, SmallInteger, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.character.character_clip import CharacterClip
    from app.models.character.character_stage_intro_page import CharacterStageIntroPage

class StageMode:
    MISSION = "MISSION"
    FREE_CHAT = "FREE_CHAT"

class EntryRelationshipStage:
    STRANGER = "STRANGER"
    ACQUAINTANCE = "ACQUAINTANCE"
    FLIRTING = "FLIRTING"
    DATING = "DATING"

class CharacterStage(Base):
    """플레이 단계 원장. 표시 정보와 대화 콘텐츠의 수정 주체를 구분한다."""
    __tablename__ = "character_stage"
    __table_args__ = (
        UniqueConstraint("character_id", "stage_no", name="uq_character_stage_no"),
        UniqueConstraint("character_id", "id", name="uq_character_stage_character_id"),
        UniqueConstraint("stage_uid", name="uq_character_stage_uid"),
        CheckConstraint("stage_no >= 1", name="ck_character_stage_no"),
        CheckConstraint("mode IN ('MISSION','FREE_CHAT')", name="ck_character_stage_mode"),
        CheckConstraint("entry_relationship_stage IN ('STRANGER','ACQUAINTANCE','FLIRTING','DATING')", name="ck_character_stage_entry_relationship"),
        CheckConstraint("turn_limit IS NULL OR turn_limit >= 1", name="ck_character_stage_turn_limit"),
        CheckConstraint("(mode = 'FREE_CHAT') = (turn_limit IS NULL)", name="ck_character_stage_mode_contract"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stage_uid: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, default=uuid.uuid4)
    character_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False)
    stage_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    entry_relationship_stage: Mapped[str] = mapped_column(String(20), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(100))
    title: Mapped[str | None] = mapped_column(String(200))
    intro_story: Mapped[str | None] = mapped_column(Text)
    goal: Mapped[str | None] = mapped_column(Text)
    turn_limit: Mapped[int | None] = mapped_column(SmallInteger)
    appearance_note: Mapped[str | None] = mapped_column(Text)
    unlock_rule: Mapped[str | None] = mapped_column(Text)
    stage_slug: Mapped[str | None] = mapped_column(Text)
    chat_content_revision: Mapped[str | None] = mapped_column(String(200))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    character: Mapped["Character"] = relationship(back_populates="stages")
    clips: Mapped[list["CharacterClip"]] = relationship(back_populates="character_stage", cascade="all, delete-orphan")
    intro_pages: Mapped[list["CharacterStageIntroPage"]] = relationship(back_populates="character_stage", cascade="all, delete-orphan")

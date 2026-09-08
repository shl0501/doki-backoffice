from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter


class VideoChatting(Base):
    __tablename__ = "video_chatting"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 이 통화가 도전한 단계(시작 시점 stage + 1). 도중에 stage 가 바뀌어도
    #: 이 통화가 무엇에 도전했는지가 남는다.
    character_stage_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("character_stage.id", ondelete="SET NULL"), index=True)
    mission_stage: Mapped[Optional[int]] = mapped_column(SmallInteger)
    #: 종료 시 판정 결과. None 이면 아직 판정 전이다.
    mission_cleared: Mapped[Optional[bool]] = mapped_column(Boolean)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[Optional[str]] = mapped_column(String(20))  # requested|active|ended|declined

    member_character: Mapped["MemberCharacter"] = relationship(back_populates="video_chattings")
    character: Mapped["Character"] = relationship(back_populates="video_chattings")
    member: Mapped["Member"] = relationship(back_populates="video_chattings")
    log_entries: Mapped[list["ChattingHistory"]] = relationship(
        back_populates="video_chatting",
    )

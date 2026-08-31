from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter


class ChattingRoom(Base):
    __tablename__ = "chatting_room"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    last_chatting_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("chatting_history.id", ondelete="SET NULL"),
        index=True,
    )

    member_character: Mapped["MemberCharacter"] = relationship(back_populates="chatting_rooms")
    member: Mapped["Member"] = relationship(back_populates="chatting_rooms")
    character: Mapped["Character"] = relationship(back_populates="chatting_rooms")
    histories: Mapped[list["ChattingHistory"]] = relationship(
        back_populates="chatting_room",
        cascade="all, delete-orphan",
        foreign_keys="ChattingHistory.chatting_room_id",
    )

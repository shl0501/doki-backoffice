from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.member.member import Member


class CharacterFollow(Base):
    __tablename__ = "character_follow"
    __table_args__ = (
        UniqueConstraint("member_id", "character_id", name="uq_character_follow_member_character"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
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

    member: Mapped["Member"] = relationship(back_populates="character_follows")
    character: Mapped["Character"] = relationship(back_populates="followers")

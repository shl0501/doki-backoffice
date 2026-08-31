from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.member.member import Member


class CharacterSwipe(Base):
    """탐색(스와이프) 기록. (member, character) 조합당 1행 = seen.

    action: 'defer'(왼쪽·다시 볼래요) | 'reject'(오른쪽·거부).
    같은 캐릭터를 다시 스와이프하면 action만 갱신(upsert)한다.
    """

    __tablename__ = "character_swipe"
    __table_args__ = (
        UniqueConstraint("member_id", "character_id", name="uq_character_swipe_member_character"),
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
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    member: Mapped["Member"] = relationship(back_populates="character_swipes")
    character: Mapped["Character"] = relationship(back_populates="swipes")

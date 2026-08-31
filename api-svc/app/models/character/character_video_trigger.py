from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_video import CharacterVideo


class CharacterVideoTrigger(Base):
    """character_video가 반응할 트리거 키워드. 한 영상에 여러 개(1:N)."""

    __tablename__ = "character_video_trigger"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_video_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character_video.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value: Mapped[str] = mapped_column(String(100), nullable=False)

    character_video: Mapped["CharacterVideo"] = relationship(back_populates="triggers")

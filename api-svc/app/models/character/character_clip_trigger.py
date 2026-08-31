from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_clip import CharacterClip


class CharacterClipTrigger(Base):
    """클립이 반응하는 상황 키워드. 한 클립에 여러 개(1:N).

    '무엇에 반응하는 영상인가'는 재생 위치가 아니라 영상 자체의 의미라서
    슬롯이 아니라 자산(character_clip)에 붙인다. 실제 매칭은 reaction 슬롯에서 쓴다.
    """

    __tablename__ = "character_clip_trigger"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character_clip.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value: Mapped[str] = mapped_column(String(100), nullable=False)

    clip: Mapped["CharacterClip"] = relationship(back_populates="triggers")

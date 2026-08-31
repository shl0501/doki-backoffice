from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_clip import CharacterClip


class CharacterClipSlot(Base):
    """클립을 '언제 재생하는가'. 자산(character_clip) 1개에 배치 N개가 달린다.

    같은 영상을 말하기 뒤 연출(followup)로도 쓰고 유저 버튼(action)으로도 쓰려면
    슬롯 두 개를 달면 된다. 파일도 media 행도 하나로 유지된다.

    play_type별로 쓰는 컬럼이 다르다:
    - speaking: mood_from(시작 무드). 도착 무드는 clip.mood다.
    - action: label(버튼 이름·필수)·icon·sort_order.
    - idle / reaction / followup: 추가 컬럼 없이 clip.mood와 clip.triggers로 고른다.
    """

    __tablename__ = "character_clip_slot"
    __table_args__ = (
        UniqueConstraint("clip_id", "play_type", name="uq_character_clip_slot_play_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character_clip.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    play_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # speaking 전용 시작 무드(mood_from → clip.mood 전환)
    mood_from: Mapped[Optional[str]] = mapped_column(String(20))
    # action 전용 버튼 표현 정보
    label: Mapped[Optional[str]] = mapped_column(String(100))
    icon: Mapped[Optional[str]] = mapped_column(String(100))
    sort_order: Mapped[Optional[int]] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    clip: Mapped["CharacterClip"] = relationship(back_populates="slots")

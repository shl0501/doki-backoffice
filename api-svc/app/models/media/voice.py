from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character


class Voice(Base):
    __tablename__ = "voice"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # voice-service(fish-audio)의 보이스 세트 이름("1-ai" 등) — 캐릭터→성우 매핑의
    # 정본이다. 통화 세션을 열 때 chat-svc 에 voiceSet 으로 실려 가서 run 에 pin 되고,
    # chat-svc 가 발화 접수(set)에 그대로 나른다. NULL 이면 그 캐릭터의 통화는
    # 음성 없이(자막만) 돈다. 유효값 대조는 voice-service `GET /voices`(sets[].set).
    voice_set: Mapped[Optional[str]] = mapped_column(Text)

    characters: Mapped[list["Character"]] = relationship(back_populates="voice")

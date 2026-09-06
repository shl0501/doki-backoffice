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
    # voice-service의 영구 UUID voice_id — 캐릭터→성우 매핑의 정본이다. 레거시 컬럼명은
    # voice_set이지만 값은 이름("1-ai" 등)이 아니다. 통화 세션을 열 때 chat-svc의
    # voiceSet으로 실려 가서 run에 pin되고, chat-svc가 발화 접수의 voice_id로 나른다.
    # NULL이면 그 캐릭터의 통화는 음성 없이(자막만) 돈다.
    # 값의 정본은 시드 번들(data/seed/content.json)이다 — 스키마는 형태만 정의한다.
    voice_set: Mapped[Optional[str]] = mapped_column(Text)

    characters: Mapped[list["Character"]] = relationship(back_populates="voice")

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character

#: 언어 토큰 문법 — chat-svc `chapter_runs.locale` 과 같다(지역 없는 기본 태그 `ko`·`en`).
#: 허용 목록은 코드가 아니라 운영자가 행을 넣는 것으로 정해지고, DB 는 문법만 검사한다.
#: PostgreSQL 정규식이라 모델이 아니라 마이그레이션(093)에만 CHECK 로 건다 — 테스트
#: 하니스(SQLite)는 `~` 를 모른다.
LANGUAGE_TAG_PATTERN = r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$"


class CharacterVoice(Base):
    """캐릭터 음성 묶음 — 언어별 voice-svc Voice 를 한 벌로 묶는다.

    캐릭터는 `character.voice_id` 로 묶음 하나를 가리키고(0..1), 묶음은 언어마다
    `CharacterVoiceLanguage` 행을 가진다. 통화 세션을 열 때 회원 언어로 그 행 하나를
    골라 chat-svc 에 `voiceId` 로 싣는다(ADR-0025). 여러 캐릭터가 같은 묶음을 가리켜도
    된다(유일 제약 없음).
    """

    __tablename__ = "character_voice"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 운영자용 라벨. 093 백필은 캐릭터 handle 을 넣는다.
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    languages: Mapped[list["CharacterVoiceLanguage"]] = relationship(
        back_populates="voice",
        cascade="all, delete-orphan",
        order_by="CharacterVoiceLanguage.language",
    )
    characters: Mapped[list["Character"]] = relationship(back_populates="voice")


class CharacterVoiceLanguage(Base):
    """묶음 × 언어 → voice-svc 의 영구 Voice UUID.

    voice-svc 의 Voice 는 언어 특화 모델 하나이고 그 언어는 voice-svc 가 안다. 여기는
    UUID 만 든다 — voice-svc 는 다른 DB 라 FK 가 없고 존재 검증도 하지 않는다(ADR-0018
    의 accepted debt 를 잇는다). 요청 언어의 행이 없으면 통화는 409 로 거절된다.
    """

    __tablename__ = "character_voice_language"
    __table_args__ = (
        UniqueConstraint("character_voice_id", "language", name="uq_character_voice_language"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_voice_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character_voice.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    #: voice-svc Voice UUID. 컬럼 이름은 060 시절 `character.voice_id` 의 뜻을 잇는다.
    voice_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)

    voice: Mapped["CharacterVoice"] = relationship(back_populates="languages")

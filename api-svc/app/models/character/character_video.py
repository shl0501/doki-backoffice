from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media
    from app.models.character.character_video_trigger import CharacterVideoTrigger


class CallVideoType:
    """통화 영상의 재생 역할(play_type).

    통화 화면은 세 종류 영상을 상황에 따라 전환한다:
    - idle: 아무 일 없을 때 재생하는 디폴트 영상. emotion(무드)별로 여러 개를 이어서 루프.
    - speaking: 캐릭터가 발화(TTS)할 때 오디오와 함께 재생.
    - reaction: 사용자 메시지에 대한 반응. triggers로 매칭해 1회 재생.
    """

    IDLE = "idle"
    SPEAKING = "speaking"
    REACTION = "reaction"

    ALL = frozenset({IDLE, SPEAKING, REACTION})


class CharacterVideo(Base):
    """캐릭터가 대화·통화에서 재생하는 AI 선택용 영상 카탈로그.

    실제 파일은 media/file_store가 담당하고, 이 테이블은 AI가 어떤 영상을 고를지
    판단하는 데 필요한 메타데이터(context·play_type·trigger·description·emotion·intent)만 가진다.
    context: 'call' | 'reaction' | 'chat'
    play_type: 'idle' | 'speaking' | 'reaction' (통화 재생 역할)
    emotion: idle=현재 무드 / speaking=도착 무드 / reaction=표정
    mood_from: speaking 전용. 시작 무드(예: happy). speaking 영상은 mood_from→emotion 전환이다.
    """

    __tablename__ = "character_video"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    context: Mapped[str] = mapped_column(String(50), nullable=False)
    # 통화 재생 역할: 'idle' | 'speaking' | 'reaction'. 미지정(None)이면 통화 재생 대상 아님.
    play_type: Mapped[Optional[str]] = mapped_column(String(20))
    description: Mapped[Optional[str]] = mapped_column(Text)
    emotion: Mapped[Optional[str]] = mapped_column(String(50))
    # speaking 전용 시작 무드. speaking 영상은 mood_from→emotion 전환을 나타낸다.
    mood_from: Mapped[Optional[str]] = mapped_column(String(50))
    intent: Mapped[Optional[str]] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="videos")
    media: Mapped["Media"] = relationship(back_populates="character_videos")
    triggers: Mapped[list["CharacterVideoTrigger"]] = relationship(
        back_populates="character_video",
        cascade="all, delete-orphan",
    )

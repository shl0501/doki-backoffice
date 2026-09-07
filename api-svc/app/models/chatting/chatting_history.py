from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.chatting.chatting_media import ChattingMedia
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.chatting.video_chatting import VideoChatting


class ChattingHistory(Base):
    """채팅·영상통화 공용 로그.

    sender_type: 'user' | 'character' | 'system'
    message_type: 'text' | 'photo' | 'call_start' | 'call_end'
    통화 마커 행은 video_chatting_id로 세션과 연결된다.
    'photo' 행은 content 에 제목만 담고 실제 사진은 chatting_media 로 media 에 연결된다.
    프롬프트 컨텍스트는 'text' 만 읽으므로(character_chat.service._recent_turns) 사진 행은
    다음 턴의 LLM 입력에 섞이지 않는다.
    """

    __tablename__ = "chatting_history"
    __table_args__ = (
        Index("ix_chatting_history_room_created", "chatting_room_id", "created_at"),
        Index(
            "ix_chatting_history_room_occurred_id",
            "chatting_room_id",
            "occurred_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chatting_room_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chatting_room.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    video_chatting_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("video_chatting.id", ondelete="SET NULL"),
        index=True,
    )
    content: Mapped[Optional[str]] = mapped_column(Text)
    sender_type: Mapped[Optional[str]] = mapped_column(String(50))
    message_type: Mapped[Optional[str]] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    chatting_room: Mapped["ChattingRoom"] = relationship(
        back_populates="histories",
        foreign_keys=[chatting_room_id],
    )
    video_chatting: Mapped[Optional["VideoChatting"]] = relationship(
        back_populates="log_entries",
    )
    media_links: Mapped[list["ChattingMedia"]] = relationship(
        back_populates="chatting_history",
        cascade="all, delete-orphan",
    )

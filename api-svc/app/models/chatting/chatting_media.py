from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.media.media import Media


class ChattingMedia(Base):
    __tablename__ = "chatting_media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chatting_history_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chatting_history.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    content_order: Mapped[Optional[int]] = mapped_column(Integer)

    media: Mapped["Media"] = relationship(back_populates="chatting_media_links")
    chatting_history: Mapped["ChattingHistory"] = relationship(back_populates="media_links")

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.gallery.gallery_media import GalleryMedia


class Gallery(Base):
    __tablename__ = "gallery"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    caption: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="galleries")
    media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )
    likes: Mapped[list["GalleryLike"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )

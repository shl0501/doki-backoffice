from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.gallery.gallery import Gallery
    from app.models.media.media import Media


class GalleryMedia(Base):
    __tablename__ = "gallery_media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gallery_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("gallery.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    content_order: Mapped[Optional[int]] = mapped_column(Integer)

    gallery: Mapped["Gallery"] = relationship(back_populates="media_links")
    media: Mapped["Media"] = relationship(back_populates="gallery_media_links")

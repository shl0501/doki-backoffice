from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.gallery.gallery import Gallery
    from app.models.member.member import Member


class GalleryLike(Base):
    __tablename__ = "gallery_like"
    __table_args__ = (
        UniqueConstraint("member_id", "gallery_id", name="uq_gallery_like_member_gallery"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gallery_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("gallery.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    gallery: Mapped["Gallery"] = relationship(back_populates="likes")
    member: Mapped["Member"] = relationship(back_populates="gallery_likes")

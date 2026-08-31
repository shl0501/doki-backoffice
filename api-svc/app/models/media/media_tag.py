from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.media.media import Media
    from app.models.media.tag import Tag


class MediaTag(Base):
    """media ↔ tag M:N 연결.

    profile(character_media)·shorts·gallery(gallery_media) 사진·영상이 모두 media 행을
    참조하므로, 태그를 media에 직접 붙이면 세 종류를 한 구조로 태깅·추천할 수 있다.
    한 미디어에 같은 태그는 한 번만(UNIQUE).
    """

    __tablename__ = "media_tag"
    __table_args__ = (
        UniqueConstraint("media_id", "tag_id", name="uq_media_tag_media_tag"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    media: Mapped["Media"] = relationship(back_populates="tag_links")
    tag: Mapped["Tag"] = relationship(back_populates="media_links")

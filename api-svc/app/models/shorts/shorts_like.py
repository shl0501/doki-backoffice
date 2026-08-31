from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member
    from app.models.shorts.shorts import Shorts


class ShortsLike(Base):
    __tablename__ = "shorts_like"
    __table_args__ = (
        UniqueConstraint("member_id", "shorts_id", name="uq_shorts_like_member_shorts"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shorts_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("shorts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    member: Mapped["Member"] = relationship(back_populates="shorts_likes")
    shorts: Mapped["Shorts"] = relationship(back_populates="likes_records")

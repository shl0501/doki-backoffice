from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class MemberSocialAuth(Base):
    __tablename__ = "member_social_auth"
    __table_args__ = (
        UniqueConstraint("social_type", "social_account", name="uq_social_auth_type_account"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    social_account: Mapped[Optional[str]] = mapped_column(String(255))
    social_type: Mapped[str] = mapped_column(String(50), nullable=False)

    member: Mapped["Member"] = relationship(back_populates="social_auths")

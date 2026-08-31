from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.credit_history import CreditHistory
    from app.models.credit.credit_lot import CreditLot
    from app.models.member.member import Member


class UserCredit(Base):
    __tablename__ = "user_credit"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_credit_user"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paid_credit: Mapped[Optional[int]] = mapped_column(Integer)
    free_credit: Mapped[Optional[int]] = mapped_column(Integer)
    total_credit: Mapped[Optional[int]] = mapped_column(Integer)

    member: Mapped["Member"] = relationship(back_populates="user_credits")
    credit_lots: Mapped[list["CreditLot"]] = relationship(
        back_populates="user_credit",
        cascade="all, delete-orphan",
    )
    histories: Mapped[list["CreditHistory"]] = relationship(
        back_populates="user_credit",
        cascade="all, delete-orphan",
    )

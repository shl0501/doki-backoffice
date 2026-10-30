from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member
    from app.models.credit.user_credit import UserCredit


class CreditHistory(Base):
    __tablename__ = "credit_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_credit_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_credit.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    transaction_type: Mapped[Optional[str]] = mapped_column(String(50))
    change_amount: Mapped[Optional[int]] = mapped_column(Integer)
    paid_amount: Mapped[Optional[int]] = mapped_column(Integer)
    free_amount: Mapped[Optional[int]] = mapped_column(Integer)
    paid_balance_after: Mapped[Optional[int]] = mapped_column(Integer)
    free_balance_after: Mapped[Optional[int]] = mapped_column(Integer)

    user_credit: Mapped["UserCredit"] = relationship(back_populates="histories")

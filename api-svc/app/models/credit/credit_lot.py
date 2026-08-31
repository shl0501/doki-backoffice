from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.user_credit import UserCredit


class CreditLot(Base):
    __tablename__ = "credit_lot"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_credit_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_credit.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credit_type: Mapped[Optional[str]] = mapped_column(String(50))
    initial_amount: Mapped[Optional[int]] = mapped_column(Integer)
    remaining_amount: Mapped[Optional[int]] = mapped_column(Integer)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    user_credit: Mapped["UserCredit"] = relationship(back_populates="credit_lots")

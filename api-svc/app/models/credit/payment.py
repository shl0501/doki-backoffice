from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.credit_package import CreditPackage
    from app.models.member.member import Member


class Payment(Base):
    __tablename__ = "payment"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    credit_package_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("credit_package.id"),
        nullable=False,
        index=True,
    )
    order_no: Mapped[Optional[str]] = mapped_column(String(100))
    provider: Mapped[Optional[str]] = mapped_column(String(50))
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    currency: Mapped[Optional[str]] = mapped_column(String(10))
    amount: Mapped[Optional[int]] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    member: Mapped[Optional["Member"]] = relationship(back_populates="payments")
    credit_package: Mapped["CreditPackage"] = relationship(back_populates="payments")

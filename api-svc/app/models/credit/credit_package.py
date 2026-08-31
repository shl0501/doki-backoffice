from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Integer, Numeric
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.payment import Payment


class CreditPackage(Base):
    __tablename__ = "credit_package"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paid_credit: Mapped[Optional[int]] = mapped_column(Integer)
    bonus_credit: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[int]] = mapped_column(Integer)

    payments: Mapped[list["Payment"]] = relationship(back_populates="credit_package")

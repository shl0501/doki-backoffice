"""The two product tables the isolated content editor needs for paid shorts."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Product(Base):
    __tablename__ = "product"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    product_type: Mapped[str] = mapped_column(String(30), nullable=False, default="shorts", server_default="shorts")
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    credit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    price_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    available_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class ProductShorts(Base):
    __tablename__ = "product_shorts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("product.id", ondelete="CASCADE"), nullable=False, index=True)
    shorts_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shorts.id", ondelete="CASCADE"), nullable=False, index=True)
    is_primary_offer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))

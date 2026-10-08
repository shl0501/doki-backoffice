from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.media.media import Media


class FileStore(Base):
    __tablename__ = "file_store"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    variant_type: Mapped[Optional[str]] = mapped_column(String(100))
    key: Mapped[Optional[str]] = mapped_column(String(512))
    # 이 파일이 어디서 왔는지 — 적재 도구가 "이미 올렸나"를 판별하는 값이다(ADR-0032).
    # 키는 무작위라 같은 원천을 다시 올리면 새 키가 나온다. 그래서 판별을 키에 맡기지 않는다.
    # 옛 구조에서 옮겨 온 행은 옛 키가 들어 있다. 화면에서 올린 파일은 비어 있다.
    source_ref: Mapped[Optional[str]] = mapped_column(String(512), index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    size_byte: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    length: Mapped[Optional[int]] = mapped_column(Integer)

    media: Mapped["Media"] = relationship(back_populates="file_stores")

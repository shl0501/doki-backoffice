from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.media.media_tag import MediaTag


class Tag(Base):
    """추천 알고리즘용 정규화 태그 사전.

    profile·shorts·gallery 등 모든 미디어가 media_tag를 통해 이 사전을 공유한다.
    같은 키워드는 한 행으로 재사용해 "이 태그를 좋아하는 유저" 류의 집계를 단순하게 만든다.
    name은 정규화(소문자·trim)해 저장하고 UNIQUE로 중복을 막는다.
    """

    __tablename__ = "tag"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    # 태그 묶음(예: 'mood'|'theme'|'style'). 미지정 가능.
    category: Mapped[Optional[str]] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    media_links: Mapped[list["MediaTag"]] = relationship(
        back_populates="tag",
        cascade="all, delete-orphan",
    )

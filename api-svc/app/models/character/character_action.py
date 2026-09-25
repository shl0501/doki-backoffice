from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media


class CharacterAction(Base):
    """캐릭터 고유 행동(signature action). 영상통화에서 유저가 버튼 클릭으로 명시적으로 발동한다.

    AI가 자동 선택하는 character_video와 달리, 유저에게 버튼으로 노출되므로
    label·icon·sort_order 같은 표현 정보를 가진다(ADR-0013).
    영상 파일은 media/file_store를 재사용한다.
    """

    __tablename__ = "character_action"
    __table_args__ = (
        CheckConstraint(
            "access_tier IN ('free','paid')",
            name="ck_character_action_access_tier",
        ),
        CheckConstraint(
            "audience_rating IN ('ALL','ADULT')",
            name="ck_character_action_audience_rating",
        ),
        CheckConstraint(
            "action_category IN ('aegyo','touch','sexy','private')",
            name="ck_character_action_action_category",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(100), nullable=False)  # 버튼 이름
    icon: Mapped[Optional[str]] = mapped_column(String(100))  # 버튼 아이콘(SF Symbol 등)
    description: Mapped[Optional[str]] = mapped_column(Text)
    sort_order: Mapped[Optional[int]] = mapped_column(Integer)  # 버튼 배치 순서
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    access_tier: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="free",
        server_default="free",
    )
    audience_rating: Mapped[str] = mapped_column(
        String(10), nullable=False, default="ALL", server_default="ALL"
    )
    action_category: Mapped[Optional[str]] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="actions")
    media: Mapped["Media"] = relationship(back_populates="character_actions")

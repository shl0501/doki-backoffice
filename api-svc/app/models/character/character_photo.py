from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media
    from app.models.member.member_photo_unlock import MemberPhotoUnlock


class PhotoAccessTier:
    """사진을 그냥 볼 수 있는지, 크레딧을 써야 볼 수 있는지.

    - free: 채팅에 그대로 붙어 나간다.
    - paid: 잠긴 채로 나가고, 해금해야 원본이 보인다. unlock_cost 크레딧을 쓴다.
    """

    FREE = "free"
    PAID = "paid"

    ALL = frozenset({FREE, PAID})
    DEFAULT = FREE


class PhotoStatus:
    """사진 수명 주기. character_clip과 같은 규칙이다."""

    DRAFT = "draft"
    LIVE = "live"
    RETIRED = "retired"

    ALL = frozenset({DRAFT, LIVE, RETIRED})


class CharacterPhoto(Base):
    """캐릭터가 채팅에서 보낼 수 있는 사진 1장.

    chatting_media는 '이미 보낸 사진'을 기록하는 자리라, 보낼 후보를 고르는 데 쓸 수 없다.
    통화 클립에 character_clip이 하는 역할을 채팅 사진에 대해 이 표가 한다. 파일 자체는
    기존 media/file_store를 재사용한다(ADR-0007).

    고르는 축은 scenario와 mood 둘이다. scenario('night_wind_down' 등)가 배경·의상·시간대를
    통째로 묶으므로 그 축들을 따로 컬럼으로 두지 않는다. 한 상황 안에서의 순서는 sort_order로
    둔다(예: 머리가 젖음 → 반쯤 마름 → 마름).
    """

    __tablename__ = "character_photo"
    __table_args__ = (
        UniqueConstraint("character_id", "photo_key", name="uq_character_photo_key"),
        Index("ix_character_photo_character_status", "character_id", "status"),
        Index("ix_character_photo_scenario", "character_id", "scenario", "mood"),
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
    # 생성 세트의 식별자. 예: 'night_wind_down.in_bed'. 다시 올리면 이 값으로 갱신한다.
    photo_key: Mapped[str] = mapped_column(String(150), nullable=False)
    # 상황. 배경·의상·시간대를 한 덩어리로 묶는 축이다.
    scenario: Mapped[str] = mapped_column(String(100), nullable=False)
    mood: Mapped[Optional[str]] = mapped_column(String(20))
    title: Mapped[Optional[str]] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text)
    # 상황 안에서의 순서. 연속성(머리 상태 등)이 뒤집히지 않게 하는 기준이다.
    sort_order: Mapped[Optional[int]] = mapped_column(Integer)

    # 유료 구분. paid면 unlock_cost 크레딧을 써야 원본을 볼 수 있다.
    access_tier: Mapped[str] = mapped_column(
        String(20), nullable=False,
        default=PhotoAccessTier.DEFAULT, server_default=PhotoAccessTier.DEFAULT,
    )
    # 해금에 드는 크레딧. free면 NULL.
    unlock_cost: Mapped[Optional[int]] = mapped_column(Integer)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PhotoStatus.DRAFT, server_default=PhotoStatus.DRAFT
    )
    # 'pipeline' | 'manual'
    source: Mapped[Optional[str]] = mapped_column(String(30))
    # 생성 계보(프롬프트·참조 이미지·생성 경로 등). 재생에는 쓰지 않는다.
    meta: Mapped[Optional[dict[str, Any]]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="photos")
    media: Mapped["Media"] = relationship(back_populates="character_photos")
    unlocks: Mapped[list["MemberPhotoUnlock"]] = relationship(
        back_populates="photo",
        cascade="all, delete-orphan",
    )

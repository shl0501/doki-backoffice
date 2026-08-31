from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_photo import CharacterPhoto
    from app.models.member.member import Member


class MemberPhotoUnlock(Base):
    """누가 어떤 유료 사진을 풀었는지.

    이 기록이 없으면 크레딧을 쓰고도 다음 접속에 다시 잠긴다. (member_id, character_photo_id)
    유일 제약이 이중 결제를 막는다 — 이미 푼 사진을 다시 요청하면 크레딧을 더 쓰지 않고
    그대로 돌려준다.

    credit_history_id는 어느 거래로 풀렸는지 가리킨다. 환불·정산 때 이 끈이 없으면
    "이 해금이 어느 결제였는가"를 되짚을 수 없다.
    """

    __tablename__ = "member_photo_unlock"
    __table_args__ = (
        UniqueConstraint(
            "member_id", "character_photo_id", name="uq_member_photo_unlock"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    character_photo_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character_photo.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 해금 시점에 실제로 차감한 크레딧. 나중에 가격이 바뀌어도 그때 얼마였는지 남는다.
    spent_credit: Mapped[Optional[int]] = mapped_column(Integer)
    credit_history_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("credit_history.id", ondelete="SET NULL"),
        index=True,
    )
    unlocked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    member: Mapped["Member"] = relationship(back_populates="photo_unlocks")
    photo: Mapped["CharacterPhoto"] = relationship(back_populates="unlocks")

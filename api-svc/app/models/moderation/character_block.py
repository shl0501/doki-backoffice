from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CharacterBlock(Base):
    """회원이 차단한 캐릭터. 탐색·쇼츠·갤러리 등 모든 노출 면에서 제외된다.

    Member/Character 에 relationship 을 걸지 않는다 — 삭제는 FK 의
    ON DELETE CASCADE 가 처리하고, 두 모델 파일을 건드리지 않아도 된다.
    """

    __tablename__ = "character_block"
    __table_args__ = (
        UniqueConstraint("member_id", "character_id", name="uq_character_block_member_character"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

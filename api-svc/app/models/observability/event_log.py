from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, BigInteger, DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EventLog(Base):
    """사용자에게서 들어온 것과 우리가 내보낸 것.

    회원·캐릭터로 걸러 보는 일이 대부분이라 그 둘만 컬럼으로 빼고, 나머지는
    `detail` 에 담는다 — 이벤트마다 필요한 필드가 달라서 컬럼으로 고정하면
    새 이벤트를 넣을 때마다 마이그레이션을 해야 한다.

    **외래키를 걸지 않는다.** 회원이 지워져도 기록은 남아야 하고, 기록 쓰기가
    본 데이터의 잠금에 걸리면 안 된다.
    """

    __tablename__ = "event_log"
    __table_args__ = (
        Index("ix_event_log_at", "at"),
        Index("ix_event_log_member_at", "member_id", "at"),
        Index("ix_event_log_kind_at", "kind", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: 무슨 일인가. "chat.turn" · "call.start" · "api.request" 처럼 점으로 나눈다.
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    member_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    character_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    #: 이벤트마다 필요한 필드가 달라 컬럼으로 고정하지 않는다.
    #: 운영은 포스트그레스(JSONB — 질의·인덱스 가능), 테스트는 sqlite(JSON).
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )

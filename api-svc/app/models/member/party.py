"""거래 당사자 — 거래 기록(결제·지갑·원장·구매·권한·사진 해금·신고)이 가리키는 상대.

회원(`member`)은 서비스를 쓰는 신원이라 탈퇴하면 지운다. 거래 기록은 처리방침이 정한 기간
(대금결제·공급 기록 5년, 신고 기록 처리 완료 후 3년) 동안 남겨야 한다. 두 생명 주기를 한 행에
겹치지 않으려고 번호를 당사자가 발급하고 회원은 그 번호를 그대로 쓴다(`member.id` → `party.id`).

- 회원이 있는 당사자: 지금 서비스를 쓰는 사람이다.
- 회원이 없는 당사자: 탈퇴한 사람이거나, 처음부터 누구인지 모르는 거래(지급 전에 환불된 스토어
  거래, 160 이전에 회원 끈이 끊긴 기록)다. 기록마다 기한이 지나면 파기하고, 남은 기록이 없으면
  당사자도 지운다(`services.member.retention`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Party(Base):
    __tablename__ = "party"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PartyContact(Base):
    """탈퇴할 때 분쟁 대응을 위해 남기는 최소 연락처. 회원 행에서 옮겨 적는다."""

    __tablename__ = "party_contact"

    party_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("party.id", ondelete="CASCADE"), primary_key=True
    )
    email: Mapped[Optional[str]] = mapped_column(String(255))
    #: `[{"type": "google", "account": "<제공자 식별자>"}]`. 같은 계정으로 다시 오면 맞춰 본다.
    social_accounts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=list
    )
    withdrawn_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CharacterStage(Base):
    """캐릭터의 단계 한 칸 — 이름과 종류.

    관계가 오르면 의상·장소가 통째로 바뀌므로 단계는 곧 '그 사람의 한 시절'이다.
    여자친구가 된 뒤에는 진도가 아니라 **오늘 어디서 만날까**를 고르는 축이 된다.

    `kind` 가 `bonus` 인 단계(특전)는 관계 단계를 전부 깬 뒤에 열린다.
    """

    __tablename__ = "character_stage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 1부터. 클립 세트의 stage 축과 같은 값이다.
    stage_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: relationship | bonus
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="relationship")
    label: Mapped[Optional[str]] = mapped_column(String(64))
    #: 의상·장소 메모(운영용). 화면에는 안 쓴다.
    look: Mapped[Optional[str]] = mapped_column(String(255))
    unlock_rule: Mapped[Optional[str]] = mapped_column(String(255))
    #: 이 단계의 이야기. 통화에 들어가기 전에 읽히는 글이라 운영용 메모(`look`)와
    #: 칸을 나눈다. 비어 있으면 앱이 제 안의 기본 문구로 떨어진다.
    story: Mapped[Optional[str]] = mapped_column(Text)
    #: 캐릭터가 통화를 열며 던지는 고정 첫 마디. 비면 chat-svc 의 공통 문구를 쓴다.
    opening_line: Mapped[Optional[str]] = mapped_column(Text)
    #: 그 첫 마디를 미리 합성해 둔 소리. 앱이 진입 화면에서 받아 두었다가 바로 튼다.
    opening_audio_url: Mapped[Optional[str]] = mapped_column(Text)
    #: 어떤 문구로 만든 소리인지. 문구가 바뀌면 이 값과 어긋나 낡은 것을 알아챈다.
    opening_audio_line: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

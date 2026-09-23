from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    SmallInteger,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter


class VideoChattingStatus(StrEnum):
    """`video_chatting.status` 의 허용 값. DB 의 `ck_video_chatting_status` 와 같은 집합이다.

    `start_call` 은 통화 행을 `ACTIVE` 로 만들고, 종료 경로(`end_call`·`abandon_call`·
    finalization)는 `ENDED` 로 바꾼다. `REQUESTED` 는 대화 목록의 수신 통화 배너가 읽는
    값이다. `DECLINED` 는 아직 쓰는 코드 경로가 없지만(주석·문서에만 있는 값) 통화
    수락·거절이 붙을 자리를 남겨 두려고 집합에 유지한다.
    """

    REQUESTED = "requested"
    ACTIVE = "active"
    ENDED = "ended"
    DECLINED = "declined"


#: CHECK 조건 문자열은 위 Enum 에서 만든다. 값 집합을 두 곳에 손으로 적지 않기 위해서다.
_STATUS_CHECK = "status IN (" + ", ".join(f"'{status.value}'" for status in VideoChattingStatus) + ")"


class VideoChatting(Base):
    __tablename__ = "video_chatting"
    __table_args__ = (
        CheckConstraint(_STATUS_CHECK, name="ck_video_chatting_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 이 통화가 도전한 단계(시작 시점 stage + 1). 도중에 stage 가 바뀌어도
    #: 이 통화가 무엇에 도전했는지가 남는다.
    character_stage_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("character_stage.id", ondelete="SET NULL"), index=True)
    mission_stage: Mapped[Optional[int]] = mapped_column(SmallInteger)
    #: 종료 시 판정 결과. None 이면 아직 판정 전이다.
    mission_cleared: Mapped[Optional[bool]] = mapped_column(Boolean)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    #: requested|active|ended|declined — `VideoChattingStatus` 참고. NOT NULL 이라
    #: 통화 행을 만드는 코드는 상태를 반드시 지정해야 한다.
    status: Mapped[str] = mapped_column(String(20), nullable=False)

    member_character: Mapped["MemberCharacter"] = relationship(back_populates="video_chattings")
    character: Mapped["Character"] = relationship(back_populates="video_chattings")
    member: Mapped["Member"] = relationship(back_populates="video_chattings")
    log_entries: Mapped[list["ChattingHistory"]] = relationship(
        back_populates="video_chatting",
    )

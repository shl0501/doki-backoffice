from __future__ import annotations

from typing import TYPE_CHECKING

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.member.member import Member
    from app.models.chatting.video_chatting import VideoChatting


class MemberCharacter(Base):
    """회원↔캐릭터 한 쌍. 이 쌍의 관계 진행 단계를 함께 들고 있다(ADR-0015).

    별도 표를 두지 않은 이유는 채팅 턴이 이미 이 행을 적재하기 때문이다
    (`_get_or_create_room`). 따로 두면 모든 메시지에 조회가 하나 붙는다.
    """

    __tablename__ = "member_character"
    __table_args__ = (
        # 진행 상태가 두 벌이 되면 안 된다. 조회 후 생성이라 동시 요청에 중복이 생길 수 있다.
        UniqueConstraint("member_id", "character_id", name="uq_member_character_pair"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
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

    #: 깬 단계 수. 0=아직 첫 미션 전, 1..3. 3이면 여자친구다.
    #: 되돌아가지 않는다 — 올릴 때 항상 max() 로 갱신한다.
    cleared_stage_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    progress_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    #: 누적 호감도. chat-svc 의 4축과 같은 이름이되 **의미가 다르다.**
    #:
    #: 저쪽 값은 판(run) 하나 안에서만 산다 — 새 판은 늘 기준값(10/10/10/5)에서
    #: 다시 시작한다. 그건 "이 판을 얼마나 잘 풀고 있나"를 재는 판정 재료다.
    #: 여기 값은 판이 끝날 때마다 그 판의 성과(끝값 − 시작값)를 더한 **누적치**다 —
    #: "이 사람이 나를 얼마나 좋아하는가".
    affinity_familiarity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    affinity_trust: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    affinity_comfort: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    affinity_attraction: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    affinity_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    #: 진행 중인 판의 시작 4축. 끝날 때 이 값을 빼서 그 판의 성과를 구한다.
    #:
    #: 기준값을 코드에 박지 않는 이유는 챕터마다 다를 수 있어서다(`entryStage`).
    #: 판이 열릴 때 chat-svc 에서 읽어 여기 적어 둔다. 판이 없으면 NULL.
    affinity_base: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )

    character: Mapped["Character"] = relationship(back_populates="member_characters")
    member: Mapped["Member"] = relationship(back_populates="member_characters")
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )

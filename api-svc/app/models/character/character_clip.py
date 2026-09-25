from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_stage import CharacterStage
    from app.models.character.character_clip_slot import CharacterClipSlot
    from app.models.character.character_clip_trigger import CharacterClipTrigger
    from app.models.media.media import Media


class ClipPlayType:
    """클립을 언제 재생하는지(배치 역할). character_clip_slot.play_type 값이다.

    - idle: 아무 일 없을 때 무드별로 이어서 도는 대기 영상.
    - speaking: 캐릭터가 발화(TTS)할 때. mood_from → clip.mood 전환이다.
    - reaction: 사용자 메시지에 대한 반응. 말하기 '전'에 재생하며 triggers로 매칭한다.
    - followup: 말하기 '뒤'에 이어붙이는 연출(포즈·애교·댄스 등).
    - action: 유저가 통화 화면 버튼을 눌러 명시적으로 발동한다(label·icon·sort_order 사용).
    """

    IDLE = "idle"
    SPEAKING = "speaking"
    REACTION = "reaction"
    FOLLOWUP = "followup"
    ACTION = "action"

    ALL = frozenset({IDLE, SPEAKING, REACTION, FOLLOWUP, ACTION})


class ClipMood:
    """클립의 무드. idle 풀을 묶는 축이자 reaction·followup을 고르는 축이다.

    좋음/나쁨 2분법이다. 생성 파이프라인이 클립마다 시작 사진을 미소/무표정으로 가르고,
    영상은 그 표정에서 시작해 같은 표정으로 돌아온다. good은 미소, bad는 무표정이다.
    무드를 지정하지 않은 클립은 idle 풀에서 good으로 취급한다.
    """

    GOOD = "good"
    BAD = "bad"

    ALL = frozenset({GOOD, BAD})
    DEFAULT = GOOD


class ClipStatus:
    """클립 수명 주기. 생성 직후 draft로 들어오고 검수를 통과해야 live가 된다.

    재생성으로 대체된 이전 세대는 retired로 내려 이력을 남긴다.
    """

    DRAFT = "draft"
    LIVE = "live"
    RETIRED = "retired"

    ALL = frozenset({DRAFT, LIVE, RETIRED})


class ClipStage:
    """이 클립이 어느 관계 단계의 통화에서 쓰이는지(ADR-0015의 stage 축).

    같은 캐릭터라도 단계가 오르면 의상·장소가 통째로 바뀐 다른 세트를 튼다. 단계 하나가
    64편 한 벌이고, 세트끼리는 clip_key가 겹친다('bow'가 단계마다 하나씩 있다). 그래서
    clip_key만으로는 자산을 특정할 수 없고 stage가 함께 있어야 한다.

    값은 member_character.stage와 같은 축을 쓴다. 다만 stage=0(시작 전)에는 통화가 아직
    없으므로 클립의 최소값은 1이다. 단계별 세트가 아직 없는 캐릭터는 전부 1에 있다.

    stage=4는 관계 단계가 아니다. 관계는 3(여자친구)에서 끝나고 member_character.stage는
    4가 되지 않는다. 4는 3을 다 채운 뒤에 열리는 특전 모드의 세트를 담는 자리이고, 앱이
    그 모드로 들어갈 때만 명시적으로 stage=4를 요청한다. 세트 구조(clip_key 64편)와
    폴백 규칙은 다른 단계와 같아서 이 축을 그대로 쓴다.
    """

    MIN = 1
    MAX = 4
    DEFAULT = 1

    # 관계 단계
    RELATIONSHIP_MAX = 3
    # 특전 모드(관계 단계가 아니다)
    BONUS = 4

    ALL = frozenset({1, 2, 3, 4})


class CharacterClip(Base):
    """캐릭터 영상 자산 1편. '이 영상이 무엇인가'만 담는다.

    '언제 재생하는가'는 character_clip_slot이 담당한다(자산 1 : 배치 N). 같은 영상을
    말하기 뒤 연출로도, 유저 버튼으로도 쓰려면 슬롯을 두 개 달면 되고 파일은 하나로 유지된다.
    영상 파일 자체는 기존 media/file_store를 재사용한다(ADR-0007).

    clip_key는 생성 카탈로그의 clip id('bow' 등)다. 파이프라인이 만든 결과물과 DB 행을
    잇는 유일한 끈이라, 나중에 무드·재생 역할을 통째로 재분류할 때 기준이 된다.
    """

    __tablename__ = "character_clip"
    __table_args__ = (
        UniqueConstraint(
            "character_stage_id",
            "clip_key",
            "generation",
            name="uq_character_clip_key_generation",
        ),

        Index("ix_character_clip_stage_status", "character_stage_id", "status"),
        CheckConstraint(
            "access_tier IN ('free','paid')",
            name="ck_character_clip_access_tier",
        ),
        CheckConstraint(
            "audience_rating IN ('ALL','ADULT')",
            name="ck_character_clip_audience_rating",
        ),
        CheckConstraint(
            "action_category IN ('aegyo','touch','sexy','private')",
            name="ck_character_clip_action_category",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_stage_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("character_stage.id", ondelete="RESTRICT"), nullable=False)
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 생성 카탈로그의 clip id. 예: 'bow', 'cheek_poke'
    clip_key: Mapped[str] = mapped_column(String(100), nullable=False)
    # 관계 단계(1..3) + 특전 모드(4). 단계마다 의상·장소가 다른 세트가 한 벌씩 있고
    # clip_key는 세트끼리 겹친다.
    # 재생성 세대. 같은 clip_key를 다시 만들면 세대를 올리고 이전 세대는 retired로 내린다.
    generation: Mapped[str] = mapped_column(
        String(20), nullable=False, default="v1", server_default="v1"
    )
    # 사람이 읽는 이름·설명(한글). 관리 화면과 AI 선택이 함께 쓴다.
    title: Mapped[Optional[str]] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text)
    mood: Mapped[Optional[str]] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ClipStatus.DRAFT, server_default=ClipStatus.DRAFT
    )
    access_tier: Mapped[str] = mapped_column(
        String(20), nullable=False, default="free", server_default="free"
    )
    audience_rating: Mapped[str] = mapped_column(
        String(10), nullable=False, default="ALL", server_default="ALL"
    )
    action_category: Mapped[Optional[str]] = mapped_column(String(20))
    # 'pipeline' | 'manual'
    source: Mapped[Optional[str]] = mapped_column(String(30))
    # 생성 계보(motion_prompt·reference_image·category·group·tier·valence·model·loop_score 등).
    # 재생에는 쓰지 않지만 "이 영상이 어떻게 만들어졌는가"의 기준이다.
    meta: Mapped[Optional[dict[str, Any]]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character_stage: Mapped["CharacterStage"] = relationship(back_populates="clips")
    media: Mapped["Media"] = relationship(back_populates="character_clips")
    slots: Mapped[list["CharacterClipSlot"]] = relationship(
        back_populates="clip",
        cascade="all, delete-orphan",
    )
    triggers: Mapped[list["CharacterClipTrigger"]] = relationship(
        back_populates="clip",
        cascade="all, delete-orphan",
    )

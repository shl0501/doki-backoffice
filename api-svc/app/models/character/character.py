from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_stage import CharacterStage
    from app.models.character.character_follow import CharacterFollow
    from app.models.character.character_media import CharacterMedia
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.gallery.gallery import Gallery
    from app.models.member.member_character import MemberCharacter
    from app.models.shorts.shorts import Shorts
    from app.models.chatting.video_chatting import VideoChatting
    from app.models.character.character_video import CharacterVideo
    from app.models.character.character_swipe import CharacterSwipe
    from app.models.character.character_action import CharacterAction
    from app.models.character.character_photo import CharacterPhoto
    from app.models.character.character_clip import CharacterClip


class Character(Base):
    __tablename__ = "character"
    __table_args__ = (
        CheckConstraint(
            "audience_rating IN ('ALL','ADULT')",
            name="ck_character_audience_rating",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_uid: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4
    )
    #: voice-svc 의 영구 Voice UUID — 캐릭터→성우 매핑의 정본. 통화 세션을 열 때 chat-svc 에
    #: `voiceId` 로 실려 run 에 pin 되고, chat-svc 가 발화 접수의 voice_id 로 나른다.
    #: NULL 이면 그 캐릭터의 통화는 음성 없이(자막만) 돈다. voice-svc 는 다른 DB 라 FK 는
    #: 없다(060). 처음 값은 시드 번들(data/seed/content.json)이 싣고, 이후 정본은 이 DB 다
    #: (어드민 `voiceId` 로 수정 — 배포의 seed load 는 이미 있는 행을 덮지 않는다).
    voice_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    name: Mapped[Optional[str]] = mapped_column(String(255))
    handle: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    gender: Mapped[Optional[str]] = mapped_column(String(50))
    age: Mapped[Optional[str]] = mapped_column(String(20))
    description: Mapped[Optional[str]] = mapped_column(Text)
    job: Mapped[Optional[str]] = mapped_column(String(100))
    height: Mapped[Optional[str]] = mapped_column(String(20))
    hobby: Mapped[Optional[str]] = mapped_column(String(255))
    likes: Mapped[Optional[str]] = mapped_column(String(255))
    tmi: Mapped[Optional[str]] = mapped_column(Text)
    audience_rating: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'ALL'"), default="ALL"
    )
    #: 통화를 열어 줄지. 영상 세트나 대화 콘텐츠가 아직 없는 캐릭터는 끈다 —
    #: 통화가 되는데 관계가 안 오르면 사용자는 이유를 알 수 없다.
    call_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true"), default=True
    )
    #: 채팅을 chat-svc 에 맡길지(ADR-0017). 편성을 매번 계산하지 않고 값으로 둔다 —
    #: `call_enabled` 와 같은 이유다. 끄면 채팅이 열리지 않고, 켜면 대사와 관계 판정을
    #: 전부 chat-svc 가 한다(로컬 폴백 없음).
    #:
    #: **새 캐릭터는 꺼진 채로 시작한다.** chat-svc 에 콘텐츠가 발행되지 않았는데 켜져
    #: 있으면 위임이 저쪽 404 로 떨어져 사용자에게 502 가 간다 — `is_active` 와 같은 이유다.
    chat_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"), default=False
    )
    #: 서비스에 내보낼지. 새로 만든 캐릭터는 비활성으로 시작한다 — chat-svc 에
    #: 콘텐츠가 발행됐는지 확인한 뒤에 열어야 한다. 기존 행은 활성으로 백필된다.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true"), default=False
    )
    media_links: Mapped[list["CharacterMedia"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    stages: Mapped[list["CharacterStage"]] = relationship(
        back_populates="character", cascade="all, delete-orphan"
    )
    galleries: Mapped[list["Gallery"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    followers: Mapped[list["CharacterFollow"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    member_characters: Mapped[list["MemberCharacter"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    shorts: Mapped[list["Shorts"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    videos: Mapped[list["CharacterVideo"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    swipes: Mapped[list["CharacterSwipe"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    photos: Mapped[list["CharacterPhoto"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    actions: Mapped[list["CharacterAction"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )

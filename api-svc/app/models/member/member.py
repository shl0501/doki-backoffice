from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Date, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_follow import CharacterFollow
    from app.models.character.character_swipe import CharacterSwipe
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.credit.credit_history import CreditHistory
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.member.auth_session import AuthSession
    from app.models.member.member_auth import MemberAuth
    from app.models.member.member_character import MemberCharacter
    from app.models.member.member_device import MemberDevice
    from app.models.member.member_photo_unlock import MemberPhotoUnlock
    from app.models.member.member_social_auth import MemberSocialAuth
    from app.models.credit.payment import Payment
    from app.models.credit.user_credit import UserCredit
    from app.models.shorts.shorts_like import ShortsLike
    from app.models.chatting.video_chatting import VideoChatting


class Member(Base):
    __tablename__ = "member"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nickname: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    #: 가입 직후 프로필 입력 화면에서 받는다. 닉네임이 비어 있으면 앱이 그 화면을 띄운다.
    birth_date: Mapped[Optional[date]] = mapped_column(Date)
    gender: Mapped[Optional[str]] = mapped_column(String(10))
    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    auth: Mapped[Optional["MemberAuth"]] = relationship(
        back_populates="member",
        uselist=False,
        cascade="all, delete-orphan",
    )
    social_auths: Mapped[list["MemberSocialAuth"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    character_follows: Mapped[list["CharacterFollow"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    gallery_likes: Mapped[list["GalleryLike"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    devices: Mapped[list["MemberDevice"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    photo_unlocks: Mapped[list["MemberPhotoUnlock"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    user_credits: Mapped[list["UserCredit"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    credit_histories: Mapped[list["CreditHistory"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    member_characters: Mapped[list["MemberCharacter"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    shorts_likes: Mapped[list["ShortsLike"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    auth_sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )
    character_swipes: Mapped[list["CharacterSwipe"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
    )

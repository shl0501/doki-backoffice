from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_media import CharacterMedia
    from app.models.chatting.chatting_media import ChattingMedia
    from app.models.media.file_store import FileStore
    from app.models.media.media_tag import MediaTag
    from app.models.gallery.gallery_media import GalleryMedia
    from app.models.shorts.shorts import Shorts
    from app.models.character.character_video import CharacterVideo
    from app.models.character.character_action import CharacterAction
    from app.models.character.character_clip import CharacterClip
    from app.models.character.character_photo import CharacterPhoto


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String(50))

    file_stores: Mapped[list["FileStore"]] = relationship(
        back_populates="media",
        cascade="all, delete-orphan",
    )
    character_media_links: Mapped[list["CharacterMedia"]] = relationship(
        back_populates="media",
    )
    gallery_media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="media",
    )
    chatting_media_links: Mapped[list["ChattingMedia"]] = relationship(
        back_populates="media",
    )
    shorts_links: Mapped[list["Shorts"]] = relationship(
        back_populates="media",
    )
    character_videos: Mapped[list["CharacterVideo"]] = relationship(
        back_populates="media",
    )
    tag_links: Mapped[list["MediaTag"]] = relationship(
        back_populates="media",
        cascade="all, delete-orphan",
    )
    character_actions: Mapped[list["CharacterAction"]] = relationship(
        back_populates="media",
    )
    character_clips: Mapped[list["CharacterClip"]] = relationship(
        back_populates="media",
    )
    character_photos: Mapped[list["CharacterPhoto"]] = relationship(
        back_populates="media",
    )

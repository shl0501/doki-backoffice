import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChapterItem(BaseModel):
    number: int
    chapter_uid: uuid.UUID = Field(serialization_alias="chapterUid")
    chat_chapter_id: str = Field(serialization_alias="chatChapterId")
    title: str
    goal: str
    turn_limit: int = Field(serialization_alias="turnLimit")
    model_config = ConfigDict(from_attributes=True)


class ChapterSyncResponse(BaseModel):
    character_id: int = Field(serialization_alias="characterId")
    chat_character_id: str = Field(serialization_alias="chatCharacterId")
    synced_at: datetime = Field(serialization_alias="syncedAt")
    synced: int
    chapters: list[ChapterItem]


class CharacterChaptersResponse(BaseModel):
    character_id: int = Field(serialization_alias="characterId")
    chapters: list[ChapterItem]

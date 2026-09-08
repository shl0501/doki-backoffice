import uuid
from datetime import datetime

from pydantic import field_validator, BaseModel, ConfigDict, Field


class ChapterItem(BaseModel):
    number: int = Field(validation_alias="stage_no")
    chapter_uid: uuid.UUID = Field(validation_alias="stage_uid", serialization_alias="chapterUid")
    chapter_slug: str | None = Field(validation_alias="stage_slug", serialization_alias="chapterSlug")
    title: str
    goal: str
    turn_limit: int | None = Field(serialization_alias="turnLimit")
    mode: str

    @field_validator("mode", mode="before")
    @classmethod
    def external_mode(cls, value):
        return "CHAPTER" if value == "MISSION" else value

    entry_stage: str = Field(validation_alias="entry_relationship_stage", serialization_alias="entryStage")
    model_config = ConfigDict(from_attributes=True)


class ChapterSyncResponse(BaseModel):
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    synced_at: datetime = Field(serialization_alias="syncedAt")
    synced: int
    chat_ready: bool = Field(serialization_alias="chatReady")
    chapters: list[ChapterItem]


class CharacterChaptersResponse(BaseModel):
    character_id: int = Field(serialization_alias="characterId")
    chapters: list[ChapterItem]

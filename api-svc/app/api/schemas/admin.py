import uuid
from typing import Annotated, Literal, Optional

from pydantic import field_validator, BaseModel, ConfigDict, Field


class AdminLoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MediaVariant(BaseModel):
    variant: str
    url: str
    size: int = 0


class MediaAsset(BaseModel):
    character_id: int
    category: str
    asset_id: str
    url: str
    variants: list[MediaVariant] = []
    last_modified: Optional[str] = None
    # 카탈로그(reactions·chat·calls) 미디어에서만 채워진다.
    description: Optional[str] = None
    triggers: list[str] = []
    emotion: Optional[str] = None
    intent: Optional[str] = None
    # 통화 재생 역할: idle | speaking | reaction
    play_type: Optional[str] = None
    # speaking 전용 시작 무드(mood_from → emotion 전환)
    mood_from: Optional[str] = None
    # profile 등 character_media 연동 미디어의 순서
    content_order: Optional[int] = None
    # profile 슬롯 구분: explore_video(탐색용 영상) | profile_photo(기본 사진)
    usage_type: Optional[str] = None
    # 추천용 태그(media_tag). profile·shorts·gallery 공통.
    tags: list[str] = []
    # 프로필 미디어일 때만 채운다. 화질 변형·썸네일을 붙이는 데 쓴다.
    media_id: Optional[int] = None


class MediaListResponse(BaseModel):
    items: list[MediaAsset]
    count: int


class MediaUploadResponse(BaseModel):
    character_id: int
    category: str
    asset_id: str
    key: str
    url: str
    # 올린 파일의 media 행 id. 화질 변형·썸네일을 이어서 붙이려면 이 값이 필요하다.
    media_id: Optional[int] = None
    # 카탈로그 미디어면 character_video 행이 함께 생성된다.
    video_id: Optional[int] = None
    description: Optional[str] = None
    triggers: list[str] = []
    # profile 등 character_media 연동이면 순서
    content_order: Optional[int] = None
    # profile 슬롯 구분(explore_video | profile_photo | stage_preview).
    # 한 파일에 슬롯을 여러 개 달았으면 쉼표로 이어서 돌려준다.
    usage_type: Optional[str] = None
    # stage_preview 슬롯의 관계 단계(1~3). 단계와 무관한 슬롯이면 None.
    stage: Optional[int] = None
    # 저장된 추천 태그(media_tag)
    tags: list[str] = []


class DeleteResponse(BaseModel):
    deleted: bool
    asset_id: str
    removed: int = 0


class UpdateVideoRequest(BaseModel):
    """카탈로그 미디어(character_video)의 설명·트리거·감정·play_type 수정. 보낸 값으로 전체 대체."""
    description: Optional[str] = Field(default=None, max_length=2000)
    triggers: list[str] = []
    emotion: Optional[str] = Field(default=None, max_length=50)
    play_type: Optional[str] = Field(default=None, pattern="^(idle|speaking|reaction)$")
    mood_from: Optional[str] = Field(default=None, max_length=50)


class AdminCharacterBase(BaseModel):
    name: str | None = None
    handle: str | None = None
    gender: str | None = None
    age: str | None = None
    job: str | None = None
    description: str | None = None
    hobby: str | None = None
    likes: str | None = None
    tmi: str | None = None


class AdminCharacterCreate(AdminCharacterBase):
    name: str
    handle: str
    #: 캐릭터 음성 묶음 id(`character_voice.id`, ADR-0025). null 이면 위임 통화는 409 다.
    voice_id: int | None = Field(default=None, alias="voiceId")
    is_active: bool = Field(default=False, alias="isActive")
    chat_enabled: bool = Field(default=False, alias="chatEnabled")
    audience_rating: Literal["ALL", "ADULT"] = Field(
        default="ALL", alias="audienceRating"
    )
    model_config = ConfigDict(populate_by_name=True)


class AdminCharacterUpdate(AdminCharacterBase):
    # UNSET 구분: 요청에 없던 필드는 model_fields_set에 없다. `voiceId: null` 은 묶음 해제다.
    voice_id: int | None = Field(default=None, alias="voiceId")
    is_active: bool | None = Field(default=None, alias="isActive")
    chat_enabled: bool | None = Field(default=None, alias="chatEnabled")
    audience_rating: Literal["ALL", "ADULT"] | None = Field(
        default=None, alias="audienceRating"
    )
    model_config = ConfigDict(populate_by_name=True)


class AdminChapterSlotResponse(BaseModel):
    number: int = Field(validation_alias="stage_no")
    chapter_uid: uuid.UUID = Field(validation_alias="stage_uid", serialization_alias="chapterUid")
    chapter_slug: str | None = Field(validation_alias="stage_slug", serialization_alias="chapterSlug")
    mode: str

    @field_validator("mode", mode="before")
    @classmethod
    def external_mode(cls, value):
        return "CHAPTER" if value == "MISSION" else value

    entry_stage: str = Field(validation_alias="entry_relationship_stage", serialization_alias="entryStage")
    turn_limit: int | None = Field(serialization_alias="turnLimit")
    model_config = ConfigDict(from_attributes=True)


class AuthoringLedgerResponse(BaseModel):
    platform_character_id: int = Field(serialization_alias="platformCharacterId")
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    is_active: bool = Field(serialization_alias="isActive")
    chat_enabled: bool = Field(serialization_alias="chatEnabled")
    chat_ready: bool = Field(serialization_alias="chatReady")
    chapter_slots: list[AdminChapterSlotResponse] = Field(
        validation_alias="stage_slots", serialization_alias="chapterSlots"
    )
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class AdminCharacterResponse(BaseModel):
    id: int
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    name: str | None
    handle: str | None
    gender: str | None
    age: str | None
    job: str | None
    description: str | None
    hobby: str | None
    likes: str | None
    tmi: str | None
    voice_id: int | None = Field(serialization_alias="voiceId")
    #: 가리키는 묶음의 언어별 Voice. 라우트가 따로 읽어 채운다(ORM relationship 을 직접
    #: 읽으면 비동기 세션에서 지연 로딩이 터진다).
    voice_bundle: "AdminCharacterVoiceResponse | None" = Field(
        default=None, serialization_alias="voice"
    )
    is_active: bool = Field(serialization_alias="isActive")
    chat_enabled: bool = Field(serialization_alias="chatEnabled")
    audience_rating: Literal["ALL", "ADULT"] = Field(
        serialization_alias="audienceRating"
    )
    chapter_slots: list[AdminChapterSlotResponse] = Field(
        default_factory=list, validation_alias="stage_slots", serialization_alias="chapterSlots"
    )
    model_config = ConfigDict(from_attributes=True)


class AdminCharacterListResponse(BaseModel):
    items: list[AdminCharacterResponse]


class AdminVoiceCharacterItem(BaseModel):
    """어떤 Voice 를 쓰는 캐릭터 한 줄. retire 가드가 운영자에게 보여 줄 만큼만 싣는다."""
    id: int
    # 컬럼이 nullable 이라 옛 행이면 null 일 수 있다(어드민 생성은 둘 다 필수).
    name: str | None
    handle: str | None


class AdminVoiceCharacterListResponse(BaseModel):
    # 비어 있으면 그 Voice 를 쓰는 캐릭터가 없다.
    items: list[AdminVoiceCharacterItem]


# ---------------- 캐릭터 음성 묶음(character_voice, ADR-0025) ----------------
#: 언어 토큰 문법 — api-svc 093 CHECK·chat-svc `chapter_runs.locale` 과 같다.
LANGUAGE_TAG_PATTERN = r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$"
LanguageTag = Annotated[str, Field(pattern=LANGUAGE_TAG_PATTERN, max_length=16)]


class AdminCharacterVoiceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    #: 언어 → voice-svc Voice UUID. 빈 채로 만들고 `PUT .../languages/{language}` 로 채워도 된다.
    languages: dict[LanguageTag, uuid.UUID] = Field(default_factory=dict)


class AdminCharacterVoiceRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AdminCharacterVoiceLanguageSet(BaseModel):
    voice_id: uuid.UUID = Field(alias="voiceId")
    model_config = ConfigDict(populate_by_name=True)


class AdminCharacterVoiceResponse(BaseModel):
    id: int
    name: str
    languages: dict[str, uuid.UUID]

    @classmethod
    def from_row(cls, row) -> "AdminCharacterVoiceResponse":
        return cls(
            id=row.id,
            name=row.name,
            languages={item.language: item.voice_id for item in row.languages},
        )


class AdminCharacterVoiceListResponse(BaseModel):
    items: list[AdminCharacterVoiceResponse]


AdminCharacterResponse.model_rebuild()

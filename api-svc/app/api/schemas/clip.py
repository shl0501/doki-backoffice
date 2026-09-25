from typing import Any, Literal, Optional

from pydantic import BaseModel


class ClipSlotItem(BaseModel):
    """클립을 언제 재생하는가(배치). 자산 1개에 여러 개 달릴 수 있다."""

    play_type: str
    mood_from: Optional[str] = None
    label: Optional[str] = None
    icon: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: bool = True


class ClipItem(BaseModel):
    """캐릭터 영상 자산 1편과 그 배치들."""

    id: int
    clip_key: str
    # 관계 단계(1..3). 단계마다 의상·장소가 다른 세트가 한 벌씩 있고 clip_key는 세트끼리 겹친다.
    stage: int = 1
    generation: str
    title: Optional[str] = None
    description: Optional[str] = None
    mood: Optional[str] = None
    status: str
    access_tier: str = "free"
    audience_rating: str = "ALL"
    action_category: Optional[str] = None
    source: Optional[str] = None
    url: str
    key: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration: Optional[int] = None
    triggers: list[str] = []
    slots: list[ClipSlotItem] = []
    meta: Optional[dict[str, Any]] = None


class ClipListResponse(BaseModel):
    character_id: int
    items: list[ClipItem]
    count: int


class ClipContentFlagsUpdate(BaseModel):
    """클립별 유료·성인 표시 메타데이터."""

    access_tier: Literal["free", "paid"] | None = None
    audience_rating: Literal["ALL", "ADULT"] | None = None
    action_category: Literal["aegyo", "touch", "sexy", "private"] | None = None


class ClipDeleteResponse(BaseModel):
    deleted: bool
    clip_key: str
    stage: int = 1
    removed: int = 0


class CallClip(BaseModel):
    """통화 화면이 재생하는 클립 1개."""

    clip_key: str
    url: str
    # speaking 전용: 역재생본. 정재생 T초 뒤 (길이-T) 지점부터 이어 재생해 되감는다.
    reverse_url: Optional[str] = None
    # 입이 움직이는 세그먼트 세트의 manifest URL. 지금은 idle 계열에만 붙는다.
    # 세그먼트를 낱개로 싣지 않는 이유는 한 세트가 49개라서다 — 목록은 매니페스트 안에 있다.
    lipsync_manifest_url: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    mood: Optional[str] = None
    triggers: list[str] = []
    # speaking 전용: 시작 무드(mood_from → mood 전환)
    mood_from: Optional[str] = None
    # action 전용: 버튼 표현 정보
    label: Optional[str] = None
    icon: Optional[str] = None
    sort_order: Optional[int] = None
    access_tier: str = "free"
    audience_rating: str = "ALL"
    action_category: Optional[str] = None


class CallClipsResponse(BaseModel):
    """통화 재생용 클립을 재생 역할별로 묶어서 반환한다. live 상태·활성 슬롯만."""

    character_id: int
    # 실제로 내려간 관계 단계. 요청한 단계의 세트가 아직 없으면 아래 단계로 내려간다.
    stage: int = 1
    # 무드 → 대기 영상 목록. 클라는 현재 무드 풀을 이어서 루프한다.
    idle: dict[str, list[CallClip]] = {}
    speaking: list[CallClip] = []
    # 말하기 전에 재생하는 반응
    reaction: list[CallClip] = []
    # 말하기 뒤에 이어붙이는 연출
    followup: list[CallClip] = []
    # 유저가 버튼으로 발동하는 상호작용
    action: list[CallClip] = []

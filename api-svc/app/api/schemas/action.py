from typing import Literal, Optional

from pydantic import BaseModel


class CharacterActionItem(BaseModel):
    """캐릭터 고유 행동 1개. 통화 화면에서 버튼으로 노출된다(ADR-0013)."""

    id: int
    label: str
    icon: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: bool = True
    url: str
    asset_id: Optional[str] = None
    access_tier: str = "free"
    audience_rating: str = "ALL"
    action_category: Optional[str] = None


class ActionContentFlagsUpdate(BaseModel):
    """레거시 특별행동의 유료·성인 표시 메타데이터."""

    access_tier: Literal["free", "paid"] | None = None
    audience_rating: Literal["ALL", "ADULT"] | None = None
    action_category: Literal["aegyo", "touch", "sexy", "private"] | None = None


class CharacterActionListResponse(BaseModel):
    character_id: int
    actions: list[CharacterActionItem]
    count: int

from typing import Optional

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


class CharacterActionListResponse(BaseModel):
    character_id: int
    actions: list[CharacterActionItem]
    count: int

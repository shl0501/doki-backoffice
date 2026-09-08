from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.character.character_stage import CharacterStage

async def require_stage_id(db: AsyncSession, character_id: int, stage_no: int) -> int:
    stage_id = await db.scalar(select(CharacterStage.id).where(CharacterStage.character_id == character_id, CharacterStage.stage_no == stage_no))
    if stage_id is None:
        raise ValueError(f"Unknown character stage: character_id={character_id}, stage_no={stage_no}")
    return stage_id

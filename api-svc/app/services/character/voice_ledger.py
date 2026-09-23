"""캐릭터 음성 묶음 CRUD — 백오피스 전용(ADR-0025).

묶음(`character_voice`)은 언어별로 voice-svc Voice UUID 를 한 벌 든다. 캐릭터는
`character.voice_id` 로 묶음 하나를 가리키고, 통화 세션을 열 때 api-svc 가 계정 콘텐츠 언어의
행 하나를 고른다. 여기서는 UUID 의 존재를 voice-svc 에 묻지 않는다(ADR-0018 accepted debt).
"""
from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.character.character_voice import CharacterVoice, CharacterVoiceLanguage

logger = logging.getLogger("dokilabs.admin")


class VoiceBundleInUse(Exception):
    """캐릭터가 가리키는 묶음은 지울 수 없다(FK RESTRICT 와 같은 뜻)."""

    def __init__(self, character_ids: list[int]):
        super().__init__(f"in use by characters {character_ids}")
        self.character_ids = character_ids


def _with_languages():
    return select(CharacterVoice).options(selectinload(CharacterVoice.languages))


async def list_bundles(db: AsyncSession) -> list[CharacterVoice]:
    rows = await db.scalars(_with_languages().order_by(CharacterVoice.id))
    return list(rows.unique())


async def get_bundle(db: AsyncSession, bundle_id: int) -> CharacterVoice | None:
    return (
        await db.scalars(_with_languages().where(CharacterVoice.id == bundle_id))
    ).unique().one_or_none()


async def create_bundle(
    db: AsyncSession, *, name: str, languages: dict[str, UUID]
) -> CharacterVoice:
    row = CharacterVoice(
        name=name,
        languages=[
            CharacterVoiceLanguage(language=tag, voice_id=voice_id)
            for tag, voice_id in sorted(languages.items())
        ],
    )
    db.add(row)
    await db.flush()
    logger.info("admin character voice created | id=%s languages=%s", row.id, sorted(languages))
    return await get_bundle(db, row.id)


async def rename_bundle(db: AsyncSession, bundle_id: int, *, name: str) -> CharacterVoice | None:
    row = await get_bundle(db, bundle_id)
    if row is None:
        return None
    row.name = name
    await db.flush()
    return row


async def set_language(
    db: AsyncSession, bundle_id: int, *, language: str, voice_id: UUID
) -> CharacterVoice | None:
    """묶음의 언어 행을 넣거나 바꾼다(upsert). 묶음이 없으면 None."""
    row = await get_bundle(db, bundle_id)
    if row is None:
        return None
    existing = next((item for item in row.languages if item.language == language), None)
    if existing is None:
        row.languages.append(CharacterVoiceLanguage(language=language, voice_id=voice_id))
    else:
        existing.voice_id = voice_id
    await db.flush()
    logger.info(
        "admin character voice language set | id=%s language=%s voice=%s",
        bundle_id, language, voice_id,
    )
    return await get_bundle(db, bundle_id)


async def remove_language(
    db: AsyncSession, bundle_id: int, *, language: str
) -> CharacterVoice | None:
    """언어 행을 지운다. 묶음이나 그 언어 행이 없으면 None — 그 언어의 통화는 이제 409 다."""
    row = await get_bundle(db, bundle_id)
    if row is None:
        return None
    existing = next((item for item in row.languages if item.language == language), None)
    if existing is None:
        return None
    row.languages.remove(existing)
    await db.flush()
    logger.info("admin character voice language removed | id=%s language=%s", bundle_id, language)
    return await get_bundle(db, bundle_id)


async def delete_bundle(db: AsyncSession, bundle_id: int) -> bool:
    """묶음을 지운다(언어 행은 CASCADE). 캐릭터가 쓰고 있으면 `VoiceBundleInUse`."""
    row = await get_bundle(db, bundle_id)
    if row is None:
        return False
    users = list(
        await db.scalars(
            select(Character.id).where(Character.voice_id == bundle_id).order_by(Character.id)
        )
    )
    if users:
        raise VoiceBundleInUse(users)
    await db.delete(row)
    await db.flush()
    logger.info("admin character voice deleted | id=%s", bundle_id)
    return True


async def bundle_exists(db: AsyncSession, bundle_id: int) -> bool:
    return bool(
        await db.scalar(select(func.count()).select_from(CharacterVoice).where(CharacterVoice.id == bundle_id))
    )

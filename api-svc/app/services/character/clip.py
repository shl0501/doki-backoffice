from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character_stage import CharacterStage
from app.services.character.stage_lookup import require_stage_id
from app.config import get_settings
from app.models.character.character_clip import (
    CharacterClip,
    ClipMood,
    ClipPlayType,
    ClipStage,
    ClipStatus,
)
from app.models.character.character_clip_slot import CharacterClipSlot
from app.models.character.character_clip_trigger import CharacterClipTrigger
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services import storage

#: 립싱크 세그먼트 세트를 가리키는 variant. 값은 manifest.json 의 key 다.
LIPSYNC_MANIFEST = "lipsync_manifest"

ORIGINAL = "original"
# 발화 클립의 역재생본. 정재생 T초 뒤 이 파일의 (길이-T) 지점부터 이어 재생하면
# 실시간 역디코딩 없이 매끄럽게 되감긴다.
REVERSE = "reverse"


def asset_id_for(clip_key: str, stage: int = ClipStage.DEFAULT) -> str:
    """S3 asset 폴더 이름. 단계마다 폴더가 달라야 세트끼리 파일을 덮어쓰지 않는다.

    1단계는 접두사 없이 clip_key 그대로다. 단계 축이 생기기 전에 올라간 파일이 전부 그
    경로에 있어서, 접두사를 붙이면 이미 서비스 중인 파일이 통째로 미아가 된다.

    구분자로 '/'를 쓰지 않는다. S3 키 규약이
    characters/{cid}/{category}/{assetId}/{variant}.{ext} 라 assetId를 한 칸으로 읽는데
    (storage.s3._parse_key), 슬래시를 넣으면 그 파싱이 어긋난다.
    """
    if stage <= ClipStage.DEFAULT:
        return clip_key
    return f"s{stage}__{clip_key}"


async def register_clip(
    db: AsyncSession,
    *,
    character_id: int,
    clip_key: str,
    key: str,
    size: int,
    is_video: bool,
    stage: int = ClipStage.DEFAULT,
    generation: str = "v1",
    title: str | None = None,
    description: str | None = None,
    mood: str | None = None,
    status: str = ClipStatus.DRAFT,
    access_tier: str | None = None,
    audience_rating: str | None = None,
    action_category: str | None = None,
    source: str | None = None,
    meta: dict[str, Any] | None = None,
    width: int | None = None,
    height: int | None = None,
    duration: int | None = None,
    slots: list[dict[str, Any]] | None = None,
    triggers: list[str] | None = None,
) -> CharacterClip:
    """S3에 올라간 영상을 자산(character_clip)으로 등록한다. 같은 클립이면 갱신한다.

    (character_id, clip_key, stage, generation)이 같으면 새 행을 만들지 않고 기존 자산의
    메타·파일 정보를 갱신하고 슬롯·트리거를 통째로 교체한다. 파이프라인이 같은 카탈로그를
    다시 돌려도 행과 파일이 늘어나지 않는다.

    stage가 다르면 clip_key가 같아도 별개의 자산이다 — 단계마다 의상·장소가 다른 세트를
    한 벌씩 두기 때문이다.
    """
    invalidate_call_clips(character_id)
    slots = slots or []
    triggers = triggers or []

    stage_id = await require_stage_id(db, character_id, stage)
    clip = await db.scalar(
        select(CharacterClip).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id).where(
            CharacterStage.character_id == character_id,
            CharacterClip.clip_key == clip_key,
            CharacterStage.stage_no == stage,
            CharacterClip.generation == generation,
        )
    )

    is_new = clip is None
    if is_new:
        media = Media(media_type="video" if is_video else "image", status="ready")
        db.add(media)
        await db.flush()
        clip = CharacterClip(
            character_stage_id=stage_id, media_id=media.id, clip_key=clip_key
        )
        db.add(clip)
        media_id = media.id
    else:
        media_id = clip.media_id

    clip.character_stage_id = stage_id
    clip.generation = generation
    clip.title = title
    clip.description = description
    clip.mood = mood
    clip.status = status
    if access_tier is not None:
        clip.access_tier = access_tier
    elif is_new:
        clip.access_tier = "free"
    if audience_rating is not None:
        clip.audience_rating = audience_rating
    elif is_new:
        clip.audience_rating = "ALL"
    if action_category is not None:
        clip.action_category = action_category
    clip.source = source
    clip.meta = meta

    # 파일 정보(file_store)도 원본 variant 한 행으로 유지한다. 재등록이면 덮어쓴다.
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == ORIGINAL
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type=ORIGINAL, key=key, size_byte=size)
        db.add(fs)
    fs.key = key
    fs.size_byte = size
    fs.width = width
    fs.height = height
    fs.length = duration

    await db.flush()

    await db.execute(delete(CharacterClipSlot).where(CharacterClipSlot.clip_id == clip.id))
    await db.execute(delete(CharacterClipTrigger).where(CharacterClipTrigger.clip_id == clip.id))
    for slot in slots:
        db.add(
            CharacterClipSlot(
                clip_id=clip.id,
                play_type=slot["play_type"],
                mood_from=slot.get("mood_from"),
                label=slot.get("label"),
                icon=slot.get("icon"),
                sort_order=slot.get("sort_order"),
                is_active=bool(slot.get("is_active", True)),
            )
        )
    for value in triggers:
        db.add(CharacterClipTrigger(clip_id=clip.id, value=value))
    await db.flush()
    return clip


def _select_clips(character_id: int):
    return (
        select(CharacterClip, FileStore).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
        .join(Media, Media.id == CharacterClip.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == ORIGINAL),
        )
        .options(selectinload(CharacterClip.character_stage), selectinload(CharacterClip.slots), selectinload(CharacterClip.triggers))
        .where(CharacterStage.character_id == character_id)
    )


async def list_clips(
    db: AsyncSession,
    character_id: int,
    *,
    status: str | None = None,
    stage: int | None = None,
) -> list[tuple[CharacterClip, FileStore]]:
    """(CharacterClip, FileStore) 튜플을 단계·clip_key 순으로 반환. 슬롯·트리거는 eager-load.

    stage를 주지 않으면 모든 단계를 섞어서 준다. 관리 화면은 전 단계를 보고 싶고 통화는
    한 단계만 봐야 해서, 거르는 쪽을 호출측에 맡긴다.
    """
    stmt = _select_clips(character_id)
    if status is not None:
        stmt = stmt.where(CharacterClip.status == status)
    if stage is not None:
        stmt = stmt.where(CharacterStage.stage_no == stage)
    rows = await db.execute(
        stmt.order_by(CharacterStage.stage_no, CharacterClip.clip_key, CharacterClip.id)
    )
    return list(rows.all())


async def get_clip(
    db: AsyncSession,
    character_id: int,
    clip_key: str,
    *,
    stage: int = ClipStage.DEFAULT,
) -> CharacterClip | None:
    return await db.scalar(
        select(CharacterClip).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id).where(
            CharacterStage.character_id == character_id,
            CharacterClip.clip_key == clip_key,
            CharacterStage.stage_no == stage,
        )
    )


async def set_reverse_variant(
    db: AsyncSession, *, media_id: int, key: str, size: int
) -> FileStore:
    """역재생본 file_store 행을 만들거나 갱신한다(같은 media에 variant 하나만 유지)."""
    # 여기는 media_id 만 알고 어느 캐릭터인지 모른다. 관리자가 가끔 하는 작업이라
    # 캐릭터를 되짚기보다 전체를 비운다 — 캐시는 다시 채우면 그만이다.
    invalidate_call_clips()
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == REVERSE
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type=REVERSE, key=key, size_byte=size)
        db.add(fs)
    fs.key = key
    fs.size_byte = size
    await db.flush()
    return fs


async def lipsync_manifest_urls(db: AsyncSession, character_id: int) -> dict[int, str]:
    """media_id -> 립싱크 세그먼트 세트의 manifest URL.

    세그먼트를 낱개로 내려주지 않는다. 한 세트가 49개(init + silent 24 + talking 24)라
    응답이 통째로 커지는데, 그 목록은 이미 매니페스트 안에 바이트 크기까지 들어 있다.
    클라이언트가 매니페스트를 받아 세그먼트 URL 을 조립한다.

    세트가 없는 클립은 키가 없다 — 지금은 idle 계열에만 붙어 있다.
    """
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key)
        .join(CharacterClip, CharacterClip.media_id == FileStore.media_id).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
        .where(
            CharacterStage.character_id == character_id,
            FileStore.variant_type == LIPSYNC_MANIFEST,
        )
    )
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


async def reverse_urls(db: AsyncSession, character_id: int) -> dict[int, str]:
    """media_id -> 역재생본 URL. 역재생 variant가 있는 클립만 담긴다."""
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key)
        .join(CharacterClip, CharacterClip.media_id == FileStore.media_id).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
        .where(
            CharacterStage.character_id == character_id,
            FileStore.variant_type == REVERSE,
        )
    )
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


async def resolve_stage(db: AsyncSession, character_id: int, stage: int) -> int:
    """요청한 단계에서 실제로 쓸 단계를 고른다. 없으면 그 아래 단계로 내려간다.

    단계별 세트를 아직 다 만들지 못한 캐릭터가 대부분이다. 3단계까지 올라간 사용자에게
    3단계 세트가 없다고 빈 통화 화면을 주면 안 되므로, 가진 것 중 가장 높은 단계를 준다.
    올라가지는 않는다 — 아직 못 본 단계의 모습을 미리 보여 주면 안 된다.
    """
    available = await db.scalars(
        select(CharacterStage.stage_no).select_from(CharacterClip).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
        .where(
            CharacterStage.character_id == character_id,
            CharacterClip.status == ClipStatus.LIVE,
            CharacterStage.stage_no <= stage,
        )
        .order_by(CharacterStage.stage_no.desc())
        .limit(1)
    )
    return available.first() or stage


# --- call_clips 캐시 -----------------------------------------------------------
# 후보 목록은 (character_id, stage)에만 의존한다. 유저·세션·통화와 무관해서, 통화마다
# 다시 읽으면 같은 65행 조인을 사람 수만큼 반복하게 된다. 캐릭터 6명 × 단계 3이면
# 항목이 최대 18개라 프로세스 메모리에 들고 있어도 부담이 없다.
#
# 관리자가 클립을 올리거나 지울 때 invalidate_call_clips()로 비운다. TTL 을 두지 않는 건
# 관리 화면에서 올리고 바로 확인하는 흐름이라 명시적 무효화가 더 정확해서다.
_CALL_CLIPS_CACHE: dict[tuple[int, int, str], dict] = {}


def invalidate_call_clips(character_id: int | None = None) -> None:
    """캐시를 비운다. character_id 를 주면 그 캐릭터만."""
    if character_id is None:
        _CALL_CLIPS_CACHE.clear()
        return
    for key in [k for k in _CALL_CLIPS_CACHE if k[0] == character_id]:
        del _CALL_CLIPS_CACHE[key]


async def call_clips(
    db: AsyncSession, character_id: int, *, stage: int = ClipStage.DEFAULT
) -> dict:
    """통화 재생용 클립을 play_type별로 묶어서 반환한다. 결과는 캐시된다."""
    # URL 은 CDN_BASE_URL 로 조립되므로 그 값이 바뀌면 캐시도 갈려야 한다(R2 전환 등).
    cache_key = (character_id, stage, get_settings().cdn_base_url)
    cached = _CALL_CLIPS_CACHE.get(cache_key)
    if cached is not None:
        return cached
    result = await _load_call_clips(db, character_id, stage=stage)
    _CALL_CLIPS_CACHE[cache_key] = result
    return result


async def _load_call_clips(
    db: AsyncSession, character_id: int, *, stage: int = ClipStage.DEFAULT
) -> dict:
    """통화 재생용 클립을 play_type별로 묶어서 반환한다.

    - idle: {무드: [클립]}  (무드 미지정은 ClipMood.DEFAULT)
      한 무드에 여러 편이면 **이 목록 순서대로 교차(순환) 재생**하는 것이 계약이다.
      클라이언트는 한 편이 끝나면 목록의 다음 idle 로 넘어가고 끝에서 처음으로 돌아온다.
      순서는 slot.sort_order 오름차순(미지정은 뒤), 같으면 clip_key 순으로 고정된다.
    - speaking / reaction / followup / action: 목록
    live 상태이고 슬롯이 활성인 것만 노출한다.

    한 통화는 한 단계의 세트만 튼다. 단계마다 의상·장소가 달라서 섞이면 클립이 넘어갈 때
    옷이 바뀐다. 요청한 단계의 세트가 없으면 아래 단계로 내려간다(resolve_stage).
    """
    resolved = await resolve_stage(db, character_id, stage)
    rows = await list_clips(db, character_id, status=ClipStatus.LIVE, stage=resolved)
    reverses = await reverse_urls(db, character_id)
    lipsyncs = await lipsync_manifest_urls(db, character_id)

    idle: dict[str, list[dict]] = {}
    grouped: dict[str, list[dict]] = {
        ClipPlayType.SPEAKING: [],
        ClipPlayType.REACTION: [],
        ClipPlayType.FOLLOWUP: [],
        ClipPlayType.ACTION: [],
    }

    for clip, fs in rows:
        url = storage.public_url(fs.key)
        triggers = [t.value for t in clip.triggers]
        for slot in clip.slots:
            if not slot.is_active:
                continue
            item = {
                "clip_key": clip.clip_key,
                "url": url,
                "reverse_url": reverses.get(clip.media_id),
                # 입이 움직이는 세그먼트 세트. 없으면 null 이고 클라이언트는
                # 지금처럼 통짜 클립을 튼다.
                "lipsync_manifest_url": lipsyncs.get(clip.media_id),
                "title": clip.title,
                "description": clip.description,
                "mood": clip.mood,
                "triggers": triggers,
                "access_tier": clip.access_tier,
                "audience_rating": clip.audience_rating,
                "action_category": clip.action_category,
            }
            if slot.play_type == ClipPlayType.IDLE:
                idle.setdefault(clip.mood or ClipMood.DEFAULT, []).append(
                    {**item, "sort_order": slot.sort_order}
                )
            elif slot.play_type == ClipPlayType.SPEAKING:
                grouped[ClipPlayType.SPEAKING].append({**item, "mood_from": slot.mood_from})
            elif slot.play_type == ClipPlayType.ACTION:
                grouped[ClipPlayType.ACTION].append(
                    {**item, "label": slot.label, "icon": slot.icon, "sort_order": slot.sort_order}
                )
            elif slot.play_type in grouped:
                grouped[slot.play_type].append(item)

    grouped[ClipPlayType.ACTION].sort(key=lambda a: (a["sort_order"] is None, a["sort_order"]))
    # idle 교차 재생 순서를 고정한다 — sort_order 오름차순(미지정은 뒤), 같으면 clip_key 순.
    # DB 반환 순서에 맡기면 배포·재업로드 때마다 순서가 흔들려 클라이언트 순환이 뒤섞인다.
    for pool in idle.values():
        pool.sort(key=lambda a: (a["sort_order"] is None, a["sort_order"], a["clip_key"]))
    return {
        "character_id": character_id,
        "stage": resolved,
        "idle": idle,
        "speaking": grouped[ClipPlayType.SPEAKING],
        "reaction": grouped[ClipPlayType.REACTION],
        "followup": grouped[ClipPlayType.FOLLOWUP],
        "action": grouped[ClipPlayType.ACTION],
    }


async def delete_clip(
    db: AsyncSession, character_id: int, clip_key: str, *, stage: int = ClipStage.DEFAULT
) -> str | None:
    """자산과 딸린 슬롯·트리거·file_store·media를 지운다. 지웠으면 S3 key를 반환한다.

    stage를 반드시 함께 받는다. clip_key가 단계마다 겹치므로 stage 없이 지우면 어느 단계의
    세트가 지워질지 알 수 없다.
    """
    invalidate_call_clips(character_id)
    row = await db.execute(
        _select_clips(character_id).where(
            CharacterClip.clip_key == clip_key, CharacterStage.stage_no == stage
        )
    )
    found = row.first()
    if found is None:
        return None
    clip, fs = found
    key = fs.key
    media_id = clip.media_id
    await db.delete(clip)
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    await db.flush()
    return key

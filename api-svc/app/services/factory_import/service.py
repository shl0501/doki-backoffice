"""넣기·지우기 순서. 사람 승인 단계는 없다 — 호출하면 바로 올라간다.

넣기:
1. 묶음 검사(표 허용 목록·이번 캐릭터 소속·키 규칙) → S3 에 파일이 다 올라왔는지 확인
2. content.segments 에 preview 로 지정하고 넣기 기록을 남긴다 → 설정 캐시(30초)보다 오래 기다린다
   (그 전에 캐릭터 행이 생기면 일반 회원 목록에 잠깐 보일 수 있다)
3. api-svc 행을 한 트랜잭션으로 넣는다(대화·통화는 꺼진 채)
4. chat-svc 발행본에 이 캐릭터를 얹는다
5. 대화·통화를 켜고 기록을 PUBLISHED 로 바꾼다 → 로그인 없는 목록·검색에 안 보이는지 본다

중간에 실패하면 그때까지 넣은 것을 되돌린다(chat 발행본 → api 행 → 노출 지정 → 기록).
"""

from __future__ import annotations

import asyncio
import logging
import urllib.parse
from datetime import datetime, timezone
from typing import Any

import httpx
import sqlalchemy as sa

from app.config import get_settings
from app.services.factory_import import api_rows, chat_overlay, segments, storage, voice_svc
from app.services.factory_import.db import api_engine, chat_engine
from app.services.factory_import.errors import Conflict, FactoryImportError, NotFound

logger = logging.getLogger(__name__)
ACTOR = "factory-import"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


async def state(character_uid: str, handle: str, tables: list[str]) -> dict[str, Any]:
    async with api_engine().connect() as conn:
        api = await api_rows.inspect(conn, character_uid, handle, tables)
        api["testers"] = len(await segments.testers(conn))
        api["imported"] = sorted(int(k) for k in await segments.registry(conn))
    async with chat_engine().connect() as conn:
        chat = await chat_overlay.inspect(conn)
    return {"api": api, "chat": chat, "voice": await voice_svc.summary()}


async def reserve(counts: dict[str, int]) -> dict[str, list[int]]:
    async with api_engine().begin() as conn:
        return await api_rows.reserve(conn, counts)


async def uploads(character_id: int, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return storage.presign(storage.plan_uploads(character_id, files))


async def import_character(payload: dict[str, Any]) -> dict[str, Any]:
    uid, handle = str(payload.get("characterUid") or ""), str(payload.get("handle") or "")
    if not uid or not handle:
        raise FactoryImportError("characterUid·handle 이 필요해요")
    bundle = api_rows.parse_bundle(payload.get("api") or {}, character_uid=uid, handle=handle)
    content = chat_overlay.parse_content(payload.get("chat") or {}, character_uid=uid)
    voice_request = voice_svc.parse_voice(payload.get("voice"))
    if voice_request is not None and api_rows.uses_own_voice_rows(bundle):
        raise FactoryImportError("voice 를 따로 보냈다면 api 묶음에는 음성 묶음 행·character.voice_id 를 넣지 않아요")
    enable = payload.get("enable") or {}
    cid = bundle.character_id
    steps: list[dict[str, Any]] = []

    def step(name: str, detail: str = "") -> None:
        steps.append({"name": name, "ok": True, "detail": detail})

    step("묶음 검사", f"캐릭터 {cid} · 표 {len(bundle.rows)}개 · 파일 {len(bundle.file_keys)}개")
    if bundle.file_keys:
        missing = await asyncio.to_thread(storage.missing_objects, bundle.file_keys)
        if missing:
            raise FactoryImportError("S3 에 아직 없는 파일이 있어요: " + ", ".join(missing[:5]))
    step("파일 확인", f"{len(bundle.file_keys)}개")
    if voice_request is not None and voice_request.voice_id:
        voice = await voice_svc.check_existing(voice_request)
        step("음성 확인", f"{voice['name']} · {voice['voiceId']}")
    else:
        voice = None

    async with api_engine().begin() as conn:
        await conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('factory-import'))"))
        if await api_rows.existing_character(conn, uid, handle) is not None:
            raise Conflict("같은 character_uid 또는 handle 이 이미 있어요")
        registry = await segments.registry(conn, lock=True)
        if str(cid) in registry:
            raise Conflict(f"캐릭터 {cid} 는 이미 넣기 기록에 있어요")
        await segments.add_preview(conn, cid)
        registry[str(cid)] = {
            "characterUid": uid,
            "handle": handle,
            "name": bundle.rows["character"][0].get("name"),
            "status": "PENDING",
            "importedAt": _now(),
            "expiresAt": payload.get("expiresAt"),
            "source": payload.get("source"),
            "voice": voice,
        }
        await segments.save_registry(conn, registry)
    wait = get_settings().factory_import_segments_wait_seconds
    step("테스터 전용 지정", f"preview · {wait:.0f}초 대기")
    await asyncio.sleep(wait)

    api_done = chat_release = None
    try:
        if voice_request is not None and voice is None:
            voice = await voice_svc.publish(
                voice_request, handle=handle, character_name=bundle.rows["character"][0].get("name")
            )
            async with api_engine().begin() as conn:
                registry = await segments.registry(conn, lock=True)
                registry[str(cid)]["voice"] = voice
                await segments.save_registry(conn, registry)
            step("음성 발행", f"{voice['name']} · {voice['voiceId']} · Fish {voice_request.fish_reference_id}")
        async with api_engine().begin() as conn:
            inserted, dropped = await api_rows.insert_bundle(
                conn,
                bundle,
                voice=None if voice is None else (voice["voiceId"], voice_request.language),
            )
        api_done = True
        step("api-svc 등록", ", ".join(f"{t} {n}" for t, n in inserted.items()))

        async with chat_engine().begin() as conn:
            chat_release = await chat_overlay.publish(conn, content, character_uid=uid, actor=ACTOR)
        step(
            "chat-svc 발행",
            f"{chat_release['releaseId']} · 캐릭터 {chat_release['characters']} · 챕터 {chat_release['chapters']}",
        )

        async with api_engine().begin() as conn:
            await api_rows.enable(conn, cid, chat=bool(enable.get("chat", True)), call=bool(enable.get("call", False)))
            registry = await segments.registry(conn, lock=True)
            registry[str(cid)].update(status="PUBLISHED", releaseId=chat_release["releaseId"], publishedAt=_now())
            await segments.save_registry(conn, registry)
        step("대화 켜기", f"대화 {bool(enable.get('chat', True))} · 통화 {bool(enable.get('call', False))}")
    except BaseException as exc:
        logger.warning("factory import failed; rolling back character %s: %s", cid, exc)
        await _rollback(cid, uid, chat_release is not None, api_done is not None, voice)
        raise

    hidden = await _check_hidden(cid, bundle.rows["character"][0].get("name") or handle)
    step("노출 확인", hidden)
    return {
        "status": "PUBLISHED",
        "characterId": cid,
        "characterUid": uid,
        "handle": handle,
        "releaseId": chat_release["releaseId"],
        "voice": voice,
        "warnings": [f"대상 DB 에 없어 뺀 열: {t}.{', '.join(c)}" for t, c in dropped.items()],
        "steps": steps,
    }


async def _rollback(cid: int, uid: str, chat: bool, api: bool, voice: dict | None) -> None:
    try:
        if chat:
            async with chat_engine().begin() as conn:
                await chat_overlay.remove(conn, character_uid=uid, actor=ACTOR)
        async with api_engine().begin() as conn:
            if api:
                await api_rows.delete_character(conn, cid)
            await segments.remove_preview(conn, cid)
            registry = await segments.registry(conn, lock=True)
            registry.pop(str(cid), None)
            await segments.save_registry(conn, registry)
        if voice and voice.get("created"):
            await voice_svc.remove(voice["voiceId"])
    except Exception:  # 되돌리기 실패는 원래 오류를 가리지 않는다 — 기록에 남은 것으로 다시 지운다
        logger.exception("factory import rollback failed for character %s", cid)


async def _check_hidden(cid: int, name: str) -> str:
    base = get_settings().factory_import_public_api_base_url.strip().rstrip("/")
    if not base:
        return "건너뜀(FACTORY_IMPORT_PUBLIC_API_BASE_URL 없음)"
    checked = 0
    async with httpx.AsyncClient(timeout=10) as client:
        for platform in ("web", "android", "ios"):
            for path in (
                "/api/v1/characters?sort=new&limit=50",
                "/api/v1/characters/search?" + urllib.parse.urlencode({"q": name, "limit": 50}),
            ):
                res = await client.get(base + path, headers={"X-Client-Platform": platform})
                if res.status_code != 200:
                    return f"확인 못함({platform} {path.split('?')[0]}: HTTP {res.status_code})"
                ids = {item.get("id") for item in (res.json().get("characters") or [])}
                if cid in ids:
                    return f"경고: 일반 사용자 목록에 보여요({platform} {path.split('?')[0]})"
                checked += 1
    return f"로그인 없는 목록·검색 {checked}곳에서 안 보임"


async def list_imported() -> list[dict[str, Any]]:
    async with api_engine().connect() as conn:
        registry = await segments.registry(conn)
    return [{"characterId": int(k), **v} for k, v in sorted(registry.items(), key=lambda kv: int(kv[0]))]


async def remove_character(cid: int) -> dict[str, Any]:
    async with api_engine().connect() as conn:
        entry = (await segments.registry(conn)).get(str(cid))
    if entry is None:
        raise NotFound(f"캐릭터 {cid} 는 이 서비스가 넣은 캐릭터가 아니에요")
    voice = entry.get("voice") or None
    async with chat_engine().begin() as conn:
        chat = await chat_overlay.remove(conn, character_uid=entry["characterUid"], actor=ACTOR)
    async with api_engine().begin() as conn:
        await conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('factory-import'))"))
        row = await api_rows.character_row(conn, cid)
        if row is not None and row["uid"] != entry["characterUid"]:
            raise Conflict(f"캐릭터 {cid} 의 UID 가 기록과 달라요. 지우지 않았어요")
        result = await api_rows.delete_character(conn, cid)
        unlisted = await segments.remove_preview(conn, cid)
        registry = await segments.registry(conn, lock=True)
        registry.pop(str(cid), None)
        await segments.save_registry(conn, registry)
    deleted_files = await asyncio.to_thread(storage.delete_objects, result["keys"]) if result["keys"] else 0
    voice_removed = None
    if voice and voice.get("created"):
        try:
            voice_removed = await voice_svc.remove(voice["voiceId"])
        except FactoryImportError as exc:
            voice_removed = f"실패 — voice-svc 에서 직접 지워 주세요({voice['voiceId']}): {exc.message}"
    return {
        "characterId": cid,
        "characterUid": entry["characterUid"],
        "chatRelease": chat,
        "deleted": result["deleted"],
        "segmentRemoved": unlisted,
        "filesDeleted": deleted_files,
        "voice": None if voice is None else {**voice, "removed": voice_removed},
    }

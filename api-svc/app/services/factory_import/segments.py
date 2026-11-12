"""`content.segments`(파일럿 테스터 전용 노출)와 넣기 기록(`factory_import.registry`) — 둘 다 app_config 한 행.

시연 캐릭터는 `pilot` 으로 지정해 `pilot_member_ids` 회원에게만 띄운다. `preview_member_ids` 는 감춘 음지
콘텐츠까지 여는 명단이라 쓰지 않는다(2026-11-13 팀 결정, api-svc `content_segments`).
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.factory_import.errors import Conflict, FactoryImportError

SEGMENTS_KEY = "content.segments"
REGISTRY_KEY = "factory_import.registry"
AUDIENCE = "pilot"
SEGMENT_KEYS = frozenset(
    {"preview_member_ids", "pilot_member_ids", "new_member_ids", "new_member_since", "characters", "shorts"}
)


async def _read(conn: AsyncConnection, key: str, *, lock: bool) -> str | None:
    sql = "SELECT value FROM app_config WHERE key = :key" + (" FOR UPDATE" if lock else "")
    row = (await conn.execute(sa.text(sql), {"key": key})).first()
    return None if row is None else row[0]


def _segments(raw: str | None) -> dict[str, Any]:
    if raw is None:
        raise FactoryImportError("content.segments 행이 없어요(api-svc 193 마이그레이션)")
    value = json.loads(raw) if raw.strip() else {}
    if not isinstance(value, dict):
        raise FactoryImportError("content.segments 값이 JSON 객체가 아니에요")
    unknown = set(value) - SEGMENT_KEYS
    if unknown:
        raise FactoryImportError("content.segments 에 모르는 키가 있어요: " + ", ".join(sorted(unknown)))
    return value


async def testers(conn: AsyncConnection) -> list[int]:
    return list(_segments(await _read(conn, SEGMENTS_KEY, lock=False)).get("pilot_member_ids") or [])


async def add_pilot(conn: AsyncConnection, character_id: int) -> dict[str, Any]:
    value = _segments(await _read(conn, SEGMENTS_KEY, lock=True))
    if not value.get("pilot_member_ids"):
        raise FactoryImportError(
            "파일럿 테스터 명단(content.segments 의 pilot_member_ids)이 비어 있어요. 회원 id 를 먼저 넣어 주세요"
        )
    characters = dict(value.get("characters") or {})
    current = characters.get(str(character_id))
    if current not in (None, AUDIENCE):
        raise Conflict(f"캐릭터 {character_id} 가 이미 {current} 로 지정돼 있어요")
    characters[str(character_id)] = AUDIENCE
    value["characters"] = characters
    await _write(conn, SEGMENTS_KEY, value)
    return value


async def remove_listing(conn: AsyncConnection, character_id: int) -> bool:
    raw = await _read(conn, SEGMENTS_KEY, lock=True)
    if raw is None:
        return False
    value = _segments(raw)
    characters = dict(value.get("characters") or {})
    if characters.pop(str(character_id), None) is None:
        return False
    value["characters"] = characters
    await _write(conn, SEGMENTS_KEY, value)
    return True


async def _write(conn: AsyncConnection, key: str, value: dict[str, Any]) -> None:
    await conn.execute(
        sa.text("UPDATE app_config SET value = :value, updated_at = now() WHERE key = :key"),
        {"key": key, "value": json.dumps(value, ensure_ascii=False, separators=(",", ":"))},
    )


# ------------------------------------------------------------------ 넣기 기록


async def registry(conn: AsyncConnection, *, lock: bool = False) -> dict[str, dict[str, Any]]:
    raw = await _read(conn, REGISTRY_KEY, lock=lock)
    value = json.loads(raw) if raw else {}
    return dict(value.get("characters") or {})


async def save_registry(conn: AsyncConnection, characters: dict[str, dict[str, Any]]) -> None:
    await conn.execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES (:key, :value, false, :description) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
        ),
        {
            "key": REGISTRY_KEY,
            "value": json.dumps({"characters": characters}, ensure_ascii=False, separators=(",", ":")),
            "description": "공장 넣기 서비스가 넣은 시연 캐릭터 기록. 지우기는 여기 있는 캐릭터만 한다.",
        },
    )

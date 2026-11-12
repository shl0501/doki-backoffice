"""api-svc 행 — 허용한 표에, 이번 캐릭터에 딸린 행만 넣고 지운다.

행 모양은 공장이 api-svc 시드 묶음 규칙(`scripts/seed.py` SEED_TABLES)대로 만든다:
`{"tables": {표: {"columns": [...], "rows": [[...], ...]}}}`. 이 모듈은 대상 DB 를 반영해
없는 열은 빼고(경고로 돌려준다), 행마다 이번 캐릭터와 이어져 있는지 본 뒤 정해진 순서로 넣는다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.factory_import.coerce import coerce
from app.services.factory_import.errors import Conflict, FactoryImportError, NotFound

#: 넣는 순서(부모 → 자식). 이 밖의 표는 받지 않는다.
INSERT_ORDER: tuple[str, ...] = (
    "character_voice",
    "character_voice_language",
    "character",
    "character_category_member",
    "character_profile_card",
    "character_stage",
    "media",
    "file_store",
    "media_tag",
    "character_stage_intro_page",
    "character_stage_intro_panel",
    "character_media",
    "character_photo",
    "character_action",
    "character_clip",
    "character_clip_slot",
    "character_clip_trigger",
    "character_video",
    "character_video_trigger",
    "gallery",
    "gallery_media",
    "shorts",
)
ALLOWED = frozenset(INSERT_ORDER)

#: 행이 이번 캐릭터의 무엇을 가리켜야 하는가. (열, 묶음) — 묶음 끝의 ? 는 비어도 된다는 뜻.
SCOPE: dict[str, tuple[tuple[str, str], ...]] = {
    "character_voice": (),
    "character_voice_language": (("character_voice_id", "voice"),),
    "character": (("voice_id", "voice?"),),
    "character_category_member": (("character_id", "character"),),
    "character_profile_card": (("character_id", "character"),),
    "character_stage": (("character_id", "character"),),
    "media": (),
    "file_store": (("media_id", "media"),),
    "media_tag": (("media_id", "media"),),
    "character_stage_intro_page": (("character_stage_id", "stage"), ("image_media_id", "media?")),
    "character_stage_intro_panel": (("character_stage_id", "stage"), ("image_media_id", "media?")),
    "character_media": (
        ("character_id", "character"),
        ("media_id", "media"),
        ("character_stage_id", "stage?"),
    ),
    "character_photo": (("character_id", "character"), ("media_id", "media")),
    "character_action": (("character_id", "character"), ("media_id", "media")),
    "character_clip": (("character_stage_id", "stage"), ("media_id", "media")),
    "character_clip_slot": (("clip_id", "clip"),),
    "character_clip_trigger": (("clip_id", "clip"),),
    "character_video": (("character_id", "character"), ("media_id", "media")),
    "character_video_trigger": (("character_video_id", "video"),),
    "gallery": (("character_id", "character"),),
    "gallery_media": (("gallery_id", "gallery"), ("media_id", "media")),
    "shorts": (("character_id", "character"), ("media_id", "media")),
}
#: 묶음 이름 → 그 묶음의 id 를 내놓는 표.
GROUP_TABLE = {
    "character": "character",
    "voice": "character_voice",
    "stage": "character_stage",
    "media": "media",
    "clip": "character_clip",
    "video": "character_video",
    "gallery": "gallery",
}
#: media 를 가리키는 표. 아무도 가리키지 않는 media 는 받지 않는다(버려진 행이 남는다).
MEDIA_USERS = (
    "file_store",
    "character_media",
    "character_photo",
    "character_action",
    "character_clip",
    "character_video",
    "gallery_media",
    "shorts",
)
#: 넣을 때 강제하는 값. 대화·통화는 chat-svc 발행이 끝난 뒤 켠다.
FORCED_CHARACTER = {"chat_enabled": False, "call_enabled": False, "is_active": True}

_KEY = r"^api-svc/(public|protected)/characters/{cid}/[0-9a-f]{{32}}/[A-Za-z0-9_.-]+$"


@dataclass
class Bundle:
    """검사를 마친 묶음. rows 는 {표: [ {열: 값} ]}."""

    character_id: int
    character_uid: str
    handle: str
    rows: dict[str, list[dict[str, Any]]]
    file_keys: list[tuple[str, int | None]] = field(default_factory=list)


def parse_bundle(raw: dict[str, Any], *, character_uid: str, handle: str) -> Bundle:
    tables = raw.get("tables")
    if not isinstance(tables, dict) or not tables:
        raise FactoryImportError("api 묶음에 tables 가 없어요")
    unknown = sorted(set(tables) - ALLOWED)
    if unknown:
        raise FactoryImportError("받지 않는 표가 있어요: " + ", ".join(unknown))
    rows: dict[str, list[dict[str, Any]]] = {}
    for name, spec in tables.items():
        columns = spec.get("columns") if isinstance(spec, dict) else None
        values = spec.get("rows") if isinstance(spec, dict) else None
        if not isinstance(columns, list) or not isinstance(values, list):
            raise FactoryImportError(f"{name}: columns·rows 가 필요해요")
        if len(columns) != len(set(columns)):
            raise FactoryImportError(f"{name}: 열 이름이 겹쳐요")
        parsed = []
        for row in values:
            if not isinstance(row, list) or len(row) != len(columns):
                raise FactoryImportError(f"{name}: 행 길이가 열 수와 달라요")
            parsed.append(dict(zip(columns, row, strict=True)))
        if parsed:
            rows[name] = parsed

    characters = rows.get("character") or []
    if len(characters) != 1:
        raise FactoryImportError("character 행은 정확히 하나여야 해요")
    character = characters[0]
    if str(character.get("character_uid")) != character_uid or character.get("handle") != handle:
        raise FactoryImportError("character 행의 character_uid·handle 이 요청과 달라요")
    if not isinstance(character.get("id"), int):
        raise FactoryImportError("character.id 는 예약받은 숫자여야 해요")
    if not rows.get("character_stage"):
        raise FactoryImportError("character_stage 가 하나 이상 있어야 해요")
    character.update(FORCED_CHARACTER)

    groups: dict[str, set[int]] = {}
    for group, table in GROUP_TABLE.items():
        ids = [r.get("id") for r in rows.get(table, [])]
        if any(not isinstance(i, int) for i in ids):
            raise FactoryImportError(f"{table}.id 는 예약받은 숫자여야 해요")
        if len(ids) != len(set(ids)):
            raise FactoryImportError(f"{table}.id 가 겹쳐요")
        groups[group] = set(ids)

    for table, table_rows in rows.items():
        for column, group in SCOPE[table]:
            optional = group.endswith("?")
            allowed = groups[group.rstrip("?")]
            for row in table_rows:
                if column not in row:
                    if optional:
                        continue
                    raise FactoryImportError(f"{table}.{column} 이 없어요")
                value = row[column]
                if value is None and optional:
                    continue
                if value not in allowed:
                    raise FactoryImportError(
                        f"{table}.{column}={value} 가 이번 캐릭터의 {group.rstrip('?')} 가 아니에요"
                    )

    used_media: set[int] = set()
    for table in MEDIA_USERS:
        used_media |= {r.get("media_id") for r in rows.get(table, [])}
    for table in ("character_stage_intro_page", "character_stage_intro_panel"):
        used_media |= {r.get("image_media_id") for r in rows.get(table, [])}
    orphan = groups["media"] - used_media
    if orphan:
        raise FactoryImportError(f"아무도 쓰지 않는 media 가 있어요: {sorted(orphan)[:5]}")

    pattern = re.compile(_KEY.format(cid=character["id"]))
    file_keys: list[tuple[str, int | None]] = []
    for row in rows.get("file_store", []):
        key = row.get("key")
        if not isinstance(key, str) or not pattern.match(key):
            raise FactoryImportError(f"file_store.key 가 api-svc 키 규칙과 달라요: {key}")
        size = row.get("size_byte")
        file_keys.append((key, size if isinstance(size, int) and size > 0 else None))
    return Bundle(character["id"], character_uid, handle, rows, file_keys)


# ------------------------------------------------------------------ DB


async def reflect(conn: AsyncConnection, names: Iterable[str]) -> dict[str, sa.Table]:
    wanted = sorted(set(names))
    present = {
        r[0]
        for r in await conn.execute(
            sa.text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_name = ANY(:names)"
            ),
            {"names": wanted},
        )
    }
    metadata = sa.MetaData()
    await conn.run_sync(lambda sync: metadata.reflect(sync, only=sorted(present)))
    return {name: metadata.tables[name] for name in present}


async def heads(conn: AsyncConnection) -> list[str]:
    return sorted(r[0] for r in await conn.execute(sa.text("SELECT version_num FROM alembic_version")))


async def existing_character(conn: AsyncConnection, uid: str, handle: str) -> int | None:
    row = (
        await conn.execute(
            sa.text(
                "SELECT id FROM character WHERE character_uid::text = :uid OR handle = :handle LIMIT 1"
            ),
            {"uid": uid, "handle": handle},
        )
    ).first()
    return None if row is None else int(row[0])


async def inspect(conn: AsyncConnection, uid: str, handle: str, names: Iterable[str]) -> dict:
    names = [n for n in names if n in ALLOWED] or list(INSERT_ORDER)
    tables = await reflect(conn, names)
    sequences = {}
    for name in names:
        seq = None
        if name in tables and "id" in tables[name].c:
            seq = (
                await conn.execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": name})
            ).scalar_one()
        sequences[name] = seq
    return {
        "heads": await heads(conn),
        "columns": {n: [c.name for c in tables[n].c] if n in tables else [] for n in names},
        "sequences": sequences,
        "existing": await existing_character(conn, uid, handle),
    }


async def reserve(conn: AsyncConnection, counts: dict[str, int]) -> dict[str, list[int]]:
    """표마다 id 를 시퀀스에서 받는다. 시드가 id 를 직접 넣어 시퀀스가 뒤처졌을 수 있어 먼저 맞춘다."""
    out: dict[str, list[int]] = {}
    for name, count in sorted(counts.items()):
        if name not in ALLOWED:
            raise FactoryImportError(f"받지 않는 표예요: {name}")
        if not isinstance(count, int) or not 0 < count <= 5000:
            raise FactoryImportError(f"{name}: 예약 수는 1~5000 이어야 해요")
        seq = (
            await conn.execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": name})
        ).scalar_one()
        if not seq:
            raise FactoryImportError(f"{name}: id 시퀀스가 없어요")
        table = sa.table(name, sa.column("id"))
        top = (await conn.execute(sa.select(sa.func.coalesce(sa.func.max(table.c.id), 0)))).scalar_one()
        await conn.execute(
            sa.text(
                "SELECT setval(CAST(:seq AS regclass), GREATEST(:top, "
                "(SELECT last_value FROM " + seq + ")), true)"
            ),
            {"seq": seq, "top": int(top) if top else 1},
        )
        result = await conn.execute(
            sa.text("SELECT nextval(CAST(:seq AS regclass)) FROM generate_series(1, :n)"),
            {"seq": seq, "n": count},
        )
        out[name] = [int(r[0]) for r in result]
    return out


def uses_own_voice_rows(bundle: Bundle) -> bool:
    """묶음이 음성 묶음 행을 직접 싣는가(voiceId 를 공장이 이미 정해 행까지 만든 경우)."""
    return bool(bundle.rows.get("character_voice") or bundle.rows.get("character_voice_language")) or (
        bundle.rows["character"][0].get("voice_id") is not None
    )


async def insert_bundle(
    conn: AsyncConnection, bundle: Bundle, *, voice: tuple[str, str] | None = None
) -> tuple[dict[str, int], dict[str, list[str]]]:
    """voice=(Voice UUID, 언어)면 음성 묶음(character_voice + character_voice_language)을 여기서 만들어
    character.voice_id 에 잇는다. 그때 묶음에는 음성 행이 없어야 한다."""
    if await existing_character(conn, bundle.character_uid, bundle.handle) is not None:
        raise Conflict("같은 character_uid 또는 handle 이 이미 있어요")
    tables = await reflect(conn, bundle.rows)
    inserted: dict[str, int] = {}
    dropped: dict[str, list[str]] = {}
    if voice is not None:
        if uses_own_voice_rows(bundle):
            raise FactoryImportError("voice 를 따로 보냈다면 api 묶음에는 음성 묶음 행·character.voice_id 를 넣지 않아요")
        voice_uuid, language = voice
        bundle_id = (
            await conn.execute(
                sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
                {"name": bundle.handle},
            )
        ).scalar_one()
        await conn.execute(
            sa.text(
                "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                "VALUES (:b, :l, CAST(:v AS uuid))"
            ),
            {"b": bundle_id, "l": language, "v": voice_uuid},
        )
        bundle.rows["character"][0]["voice_id"] = int(bundle_id)
        inserted["character_voice"] = 1
        inserted["character_voice_language"] = 1
    for name in INSERT_ORDER:
        table_rows = bundle.rows.get(name)
        if not table_rows:
            continue
        table = tables.get(name)
        if table is None:
            raise FactoryImportError(f"{name}: 대상 DB 에 표가 없어요")
        live = {c.name: c for c in table.c}
        lost = sorted({k for row in table_rows for k in row} - set(live))
        if lost:
            dropped[name] = lost
        values = [
            {k: coerce(live[k], v) for k, v in row.items() if k in live} for row in table_rows
        ]
        await conn.execute(sa.insert(table), values)
        inserted[name] = len(values)
    return inserted, dropped


async def enable(conn: AsyncConnection, character_id: int, *, chat: bool, call: bool) -> None:
    result = await conn.execute(
        sa.text("UPDATE character SET chat_enabled = :chat, call_enabled = :call WHERE id = :id"),
        {"chat": chat, "call": call, "id": character_id},
    )
    if result.rowcount != 1:
        raise NotFound("켤 캐릭터 행이 없어요")


async def character_row(conn: AsyncConnection, character_id: int) -> dict | None:
    row = (
        await conn.execute(
            sa.text("SELECT id, character_uid::text AS uid, handle, voice_id FROM character WHERE id = :id"),
            {"id": character_id},
        )
    ).mappings().first()
    return None if row is None else dict(row)


async def _ids(conn: AsyncConnection, sql: str, params: dict) -> set[int]:
    return {int(r[0]) for r in await conn.execute(sa.text(sql), params) if r[0] is not None}


async def _restricting(conn: AsyncConnection, parent: str) -> list[tuple[str, str]]:
    """parent.id 를 CASCADE·SET NULL 없이 가리키는 (표, 열). 지우기 전에 그 행을 먼저 지운다."""
    result = await conn.execute(
        sa.text(
            """
            SELECT cl.relname, a.attname
            FROM pg_constraint c
            JOIN pg_class cl ON cl.oid = c.conrelid
            JOIN pg_class p ON p.oid = c.confrelid
            JOIN pg_namespace n ON n.oid = p.relnamespace
            JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
            WHERE c.contype = 'f' AND p.relname = :parent AND n.nspname = current_schema()
              AND c.confdeltype IN ('a', 'r')
              AND array_length(c.conkey, 1) = 1
            """
        ),
        {"parent": parent},
    )
    return [(r[0], r[1]) for r in result]


async def _delete_restricting(conn: AsyncConnection, parent: str, ids: set[int]) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not ids:
        return counts
    for table, column in await _restricting(conn, parent):
        result = await conn.execute(
            sa.text(f'DELETE FROM "{table}" WHERE "{column}" = ANY(:ids)'), {"ids": sorted(ids)}
        )
        if result.rowcount:
            counts[table] = counts.get(table, 0) + result.rowcount
    return counts


async def delete_character(conn: AsyncConnection, character_id: int) -> dict[str, Any]:
    """캐릭터와 그 캐릭터만 쓰는 미디어를 지운다. 지울 S3 키를 돌려준다."""
    row = await character_row(conn, character_id)
    if row is None:
        return {"deleted": {}, "keys": []}
    p = {"cid": character_id}
    stages = await _ids(conn, "SELECT id FROM character_stage WHERE character_id = :cid", p)
    sp = {"ids": sorted(stages) or [-1]}
    media: set[int] = set()
    for sql, params in (
        ("SELECT media_id FROM character_media WHERE character_id = :cid", p),
        ("SELECT media_id FROM character_photo WHERE character_id = :cid", p),
        ("SELECT media_id FROM character_action WHERE character_id = :cid", p),
        ("SELECT media_id FROM character_video WHERE character_id = :cid", p),
        ("SELECT media_id FROM shorts WHERE character_id = :cid", p),
        ("SELECT gm.media_id FROM gallery_media gm JOIN gallery g ON g.id = gm.gallery_id WHERE g.character_id = :cid", p),
        ("SELECT media_id FROM character_clip WHERE character_stage_id = ANY(:ids)", sp),
        ("SELECT image_media_id FROM character_stage_intro_page WHERE character_stage_id = ANY(:ids)", sp),
        ("SELECT image_media_id FROM character_stage_intro_panel WHERE character_stage_id = ANY(:ids)", sp),
    ):
        media |= await _ids(conn, sql, params)
    keys = [
        r[0]
        for r in await conn.execute(
            sa.text("SELECT key FROM file_store WHERE media_id = ANY(:ids) AND key IS NOT NULL"),
            {"ids": sorted(media) or [-1]},
        )
    ]
    deleted: dict[str, int] = {}
    for table in ("character_clip", "character_stage_intro_panel", "character_stage_intro_page"):
        result = await conn.execute(
            sa.text(f"DELETE FROM {table} WHERE character_stage_id = ANY(:ids)"), sp
        )
        deleted[table] = result.rowcount
    result = await conn.execute(sa.text("DELETE FROM character_media WHERE character_id = :cid"), p)
    deleted["character_media"] = result.rowcount
    for table, count in (await _delete_restricting(conn, "character_stage", stages)).items():
        deleted[table] = deleted.get(table, 0) + count
    for table, count in (await _delete_restricting(conn, "character", {character_id})).items():
        deleted[table] = deleted.get(table, 0) + count
    result = await conn.execute(sa.text("DELETE FROM character WHERE id = :cid"), p)
    deleted["character"] = result.rowcount
    if row["voice_id"] is not None:
        still_used = (
            await conn.execute(
                sa.text("SELECT 1 FROM character WHERE voice_id = :v LIMIT 1"), {"v": row["voice_id"]}
            )
        ).first()
        if still_used is None:
            result = await conn.execute(
                sa.text("DELETE FROM character_voice WHERE id = :v"), {"v": row["voice_id"]}
            )
            deleted["character_voice"] = result.rowcount
    if media:
        for table, count in (await _delete_restricting(conn, "media", media)).items():
            deleted[table] = deleted.get(table, 0) + count
        result = await conn.execute(
            sa.text("DELETE FROM media WHERE id = ANY(:ids)"), {"ids": sorted(media)}
        )
        deleted["media"] = result.rowcount
    return {"deleted": {k: v for k, v in deleted.items() if v}, "keys": keys}

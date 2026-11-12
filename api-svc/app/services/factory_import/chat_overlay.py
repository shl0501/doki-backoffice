"""chat-svc 콘텐츠 — 현재 발행본 위에 캐릭터 하나를 얹거나 뺀 새 발행본을 만든다.

chat-svc `scripts/db_ops/replace_corrected_character_content.py` 와 같은 방식이다. 버전 행은 불변이라
같은 (키, revision) 이 있으면 payload_hash 가 같을 때만 다시 쓴다. 다른 캐릭터의 소속은 그대로
복사하고, 바뀌지 않았는지 확인한 뒤 head 를 옮긴다. 컴파일(형식 변환)은 공장이 chat-svc 코드로 한다.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.factory_import.errors import Conflict, FactoryImportError

SCHEMA = "content"
#: chat-svc 전체 발행기(content_cli)와 backoffice 승격 발행기가 잡는 잠금. 둘 다 잡아 줄을 세운다.
CHAT_PUBLISH_LOCK = "relationship-quest-content-publish"
BACKOFFICE_PUBLISH_LOCK = 7_152_021_337_047_001_119
_HASH = re.compile(r"^[0-9a-f]{64}$")

_m = sa.MetaData(schema=SCHEMA)
characters = sa.Table("characters", _m, sa.Column("character_uid", sa.Uuid))
chapters = sa.Table(
    "chapters", _m, sa.Column("chapter_uid", sa.Uuid), sa.Column("character_uid", sa.Uuid)
)
character_versions = sa.Table(
    "character_versions",
    _m,
    sa.Column("id", sa.BigInteger),
    sa.Column("character_uid", sa.Uuid),
    sa.Column("revision", sa.Text),
    sa.Column("slug", sa.Text),
    sa.Column("name", sa.Text),
    sa.Column("tagline", sa.Text),
    sa.Column("display_order", sa.Integer),
    sa.Column("persona", sa.JSON),
    sa.Column("payload_hash", sa.Text),
)
chapter_versions = sa.Table(
    "chapter_versions",
    _m,
    sa.Column("id", sa.BigInteger),
    sa.Column("chapter_uid", sa.Uuid),
    sa.Column("revision", sa.Text),
    sa.Column("source_chapter_revision", sa.Text),
    sa.Column("slug", sa.Text),
    sa.Column("number", sa.Integer),
    sa.Column("title", sa.Text),
    sa.Column("goal", sa.Text),
    sa.Column("turn_limit", sa.Integer),
    sa.Column("entry_stage", sa.Text),
    sa.Column("kernel_ready", sa.Boolean),
    sa.Column("payload", sa.JSON),
    sa.Column("payload_hash", sa.Text),
)
generation_profile_versions = sa.Table(
    "generation_profile_versions",
    _m,
    sa.Column("id", sa.BigInteger),
    sa.Column("revision", sa.Text),
    sa.Column("payload", sa.JSON),
    sa.Column("payload_hash", sa.Text),
)
content_releases = sa.Table(
    "content_releases",
    _m,
    sa.Column("id", sa.Text),
    sa.Column("previous_release_id", sa.Text),
    sa.Column("source_commit", sa.Text),
    sa.Column("manifest_hash", sa.Text),
    sa.Column("published_by", sa.Text),
)
release_characters = sa.Table(
    "release_characters",
    _m,
    sa.Column("release_id", sa.Text),
    sa.Column("character_uid", sa.Uuid),
    sa.Column("locale", sa.Text),
    sa.Column("character_version_id", sa.BigInteger),
    sa.Column("display_order", sa.Integer),
)
release_chapters = sa.Table(
    "release_chapters",
    _m,
    sa.Column("release_id", sa.Text),
    sa.Column("character_uid", sa.Uuid),
    sa.Column("chapter_uid", sa.Uuid),
    sa.Column("locale", sa.Text),
    sa.Column("chapter_version_id", sa.BigInteger),
    sa.Column("generation_profile_version_id", sa.BigInteger),
    sa.Column("number", sa.Integer),
)
content_release_head = sa.Table(
    "content_release_head", _m, sa.Column("singleton", sa.SmallInteger), sa.Column("release_id", sa.Text)
)


def _uuid(value: Any, what: str) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        raise FactoryImportError(f"{what} 가 UUID 가 아니에요: {value}") from None


def _need(item: dict, keys: tuple[str, ...], what: str) -> None:
    missing = [k for k in keys if k not in item]
    if missing:
        raise FactoryImportError(f"{what} 에 {', '.join(missing)} 가 없어요")


def parse_content(raw: dict[str, Any], *, character_uid: str) -> dict[str, list[dict]]:
    """공장이 chat-svc 컴파일러로 만든 결과를 검사한다. 모두 이 캐릭터의 것이어야 한다."""
    uid = _uuid(character_uid, "characterUid")
    out = {
        name: list(raw.get(name) or [])
        for name in (
            "characterVersions",
            "chapterVersions",
            "generationProfiles",
            "releaseCharacters",
            "releaseChapters",
        )
    }
    if not out["characterVersions"] or not out["releaseCharacters"]:
        raise FactoryImportError("chat 콘텐츠에 캐릭터 버전·소속이 없어요")
    if not out["releaseChapters"]:
        raise FactoryImportError("chat 콘텐츠에 챕터 소속이 없어요")
    for item in out["characterVersions"]:
        _need(item, ("characterUid", "revision", "name", "tagline", "displayOrder", "persona", "payloadHash"), "characterVersions")
        if _uuid(item["characterUid"], "characterUid") != uid:
            raise FactoryImportError("다른 캐릭터의 버전이 섞여 있어요")
    for item in out["chapterVersions"]:
        _need(
            item,
            ("chapterUid", "revision", "sourceChapterRevision", "number", "title", "goal",
             "entryStage", "kernelReady", "payload", "payloadHash"),
            "chapterVersions",
        )
    for item in out["generationProfiles"]:
        _need(item, ("revision", "payload", "payloadHash"), "generationProfiles")
    for name in ("characterVersions", "chapterVersions", "generationProfiles"):
        for item in out[name]:
            if not isinstance(item["payloadHash"], str) or not _HASH.match(item["payloadHash"]):
                raise FactoryImportError(f"{name}.payloadHash 는 chat-svc 컴파일러가 만든 sha256 이어야 해요")
    char_revisions = {i["revision"] for i in out["characterVersions"]}
    chapter_revisions = {(str(_uuid(i["chapterUid"], "chapterUid")), i["revision"]) for i in out["chapterVersions"]}
    generation_revisions = {i["revision"] for i in out["generationProfiles"]}
    for item in out["releaseCharacters"]:
        _need(item, ("characterUid", "locale", "characterRevision", "displayOrder"), "releaseCharacters")
        if _uuid(item["characterUid"], "characterUid") != uid:
            raise FactoryImportError("다른 캐릭터의 소속이 섞여 있어요")
        if item["characterRevision"] not in char_revisions:
            raise FactoryImportError(f"보내지 않은 캐릭터 버전을 가리켜요: {item['characterRevision']}")
    for item in out["releaseChapters"]:
        _need(
            item,
            ("characterUid", "chapterUid", "locale", "chapterRevision", "generationProfileRevision", "number"),
            "releaseChapters",
        )
        if _uuid(item["characterUid"], "characterUid") != uid:
            raise FactoryImportError("다른 캐릭터의 챕터 소속이 섞여 있어요")
        key = (str(_uuid(item["chapterUid"], "chapterUid")), item["chapterRevision"])
        if key not in chapter_revisions:
            raise FactoryImportError(f"보내지 않은 챕터 버전을 가리켜요: {key[1]}")
        if item["generationProfileRevision"] not in generation_revisions:
            raise FactoryImportError(
                f"보내지 않은 생성 프로필을 가리켜요: {item['generationProfileRevision']}"
            )
    return out


async def inspect(conn: AsyncConnection) -> dict[str, Any]:
    allowed = (
        await conn.execute(
            sa.text("SELECT has_table_privilege(current_user, 'public.alembic_version', 'SELECT')")
        )
    ).scalar_one()
    heads = (
        sorted(r[0] for r in await conn.execute(sa.text("SELECT version_num FROM public.alembic_version")))
        if allowed
        else []
    )
    head = (
        await conn.execute(sa.select(content_release_head.c.release_id).where(content_release_head.c.singleton == 1))
    ).scalar_one_or_none()
    counts = {"characters": 0, "chapters": 0}
    if head is not None:
        counts["characters"] = (
            await conn.execute(
                sa.select(sa.func.count(sa.distinct(release_characters.c.character_uid))).where(
                    release_characters.c.release_id == head
                )
            )
        ).scalar_one()
        counts["chapters"] = (
            await conn.execute(
                sa.select(sa.func.count()).select_from(release_chapters).where(release_chapters.c.release_id == head)
            )
        ).scalar_one()
    return {"heads": heads, "releaseHead": head, **counts}


async def _lock_head(conn: AsyncConnection) -> tuple[str, str]:
    await conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": CHAT_PUBLISH_LOCK})
    await conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": BACKOFFICE_PUBLISH_LOCK})
    row = (
        await conn.execute(
            sa.select(content_release_head.c.release_id, content_releases.c.manifest_hash)
            .select_from(
                content_release_head.join(content_releases, content_releases.c.id == content_release_head.c.release_id)
            )
            .where(content_release_head.c.singleton == 1)
            .with_for_update(of=content_release_head)
        )
    ).first()
    if row is None:
        raise FactoryImportError("chat-svc 발행본(head)이 없어요")
    return row.release_id, row.manifest_hash


async def _reuse_or_insert(conn: AsyncConnection, table: sa.Table, key: dict, values: dict, payload_hash: str) -> int:
    predicate = sa.and_(*(table.c[k] == v for k, v in key.items()))
    existing = (await conn.execute(sa.select(table.c.id, table.c.payload_hash).where(predicate))).first()
    if existing is not None:
        if existing.payload_hash != payload_hash:
            raise Conflict(
                f"{table.name} 의 같은 revision 이 다른 내용으로 이미 있어요({', '.join(map(str, key.values()))}). "
                "revision 을 올려서 다시 보내 주세요"
            )
        return int(existing.id)
    return int(
        (
            await conn.execute(
                sa.insert(table).values(**key, **values, payload_hash=payload_hash).returning(table.c.id)
            )
        ).scalar_one()
    )


async def _memberships(conn: AsyncConnection, release_id: str) -> tuple[set[tuple], set[tuple]]:
    chars = {
        tuple(r)
        for r in await conn.execute(
            sa.select(
                release_characters.c.character_uid,
                release_characters.c.locale,
                release_characters.c.character_version_id,
                release_characters.c.display_order,
            ).where(release_characters.c.release_id == release_id)
        )
    }
    chaps = {
        tuple(r)
        for r in await conn.execute(
            sa.select(
                release_chapters.c.character_uid,
                release_chapters.c.chapter_uid,
                release_chapters.c.locale,
                release_chapters.c.chapter_version_id,
                release_chapters.c.generation_profile_version_id,
                release_chapters.c.number,
            ).where(release_chapters.c.release_id == release_id)
        )
    }
    return chars, chaps


async def _new_release(conn: AsyncConnection, head: str, head_hash: str, label: str, material: Any, actor: str) -> str:
    release_id = f"release-{uuid.uuid4().hex}"
    digest = hashlib.sha256(
        f"{head_hash}|{label}|{json.dumps(material, sort_keys=True, default=str)}".encode()
    ).hexdigest()
    await conn.execute(
        sa.insert(content_releases).values(
            id=release_id, previous_release_id=head, manifest_hash=digest, published_by=actor
        )
    )
    return release_id


async def _copy_except(conn: AsyncConnection, head: str, release_id: str, uid: uuid.UUID) -> None:
    await conn.execute(
        sa.text(
            "INSERT INTO content.release_characters (release_id, character_uid, locale, character_version_id, display_order) "
            "SELECT :new, character_uid, locale, character_version_id, display_order "
            "FROM content.release_characters WHERE release_id = :old AND character_uid <> :uid"
        ),
        {"new": release_id, "old": head, "uid": uid},
    )
    await conn.execute(
        sa.text(
            "INSERT INTO content.release_chapters (release_id, character_uid, chapter_uid, locale, chapter_version_id, "
            "generation_profile_version_id, number) "
            "SELECT :new, character_uid, chapter_uid, locale, chapter_version_id, generation_profile_version_id, number "
            "FROM content.release_chapters WHERE release_id = :old AND character_uid <> :uid"
        ),
        {"new": release_id, "old": head, "uid": uid},
    )


async def _advance(conn: AsyncConnection, head: str, release_id: str, uid: uuid.UUID) -> None:
    before_c, before_p = await _memberships(conn, head)
    after_c, after_p = await _memberships(conn, release_id)
    if {r for r in before_c if r[0] != uid} != {r for r in after_c if r[0] != uid}:
        raise FactoryImportError("다른 캐릭터의 소속이 바뀌었어요. 발행을 취소했어요")
    if {r for r in before_p if r[0] != uid} != {r for r in after_p if r[0] != uid}:
        raise FactoryImportError("다른 캐릭터의 챕터 소속이 바뀌었어요. 발행을 취소했어요")
    result = await conn.execute(
        sa.update(content_release_head)
        .where(content_release_head.c.singleton == 1, content_release_head.c.release_id == head)
        .values(release_id=release_id)
    )
    if result.rowcount != 1:
        raise Conflict("chat-svc 발행본이 도중에 바뀌었어요. 다시 시도해 주세요")


async def publish(conn: AsyncConnection, content: dict[str, list[dict]], *, character_uid: str, actor: str) -> dict[str, Any]:
    """이 캐릭터를 현재 발행본에 얹는다(이미 있으면 이 캐릭터만 바꾼다). 호출한 쪽이 커밋한다."""
    uid = _uuid(character_uid, "characterUid")
    head, head_hash = await _lock_head(conn)

    chapter_owner = {
        _uuid(i["chapterUid"], "chapterUid"): uid for i in content["releaseChapters"]
    }
    await conn.execute(
        sa.text("INSERT INTO content.characters (character_uid) VALUES (:uid) ON CONFLICT (character_uid) DO NOTHING"),
        {"uid": uid},
    )
    for chapter_uid in chapter_owner:
        await conn.execute(
            sa.text(
                "INSERT INTO content.chapters (chapter_uid, character_uid) VALUES (:c, :u) "
                "ON CONFLICT (chapter_uid) DO NOTHING"
            ),
            {"c": chapter_uid, "u": uid},
        )
    owners = {
        r[0]: r[1]
        for r in await conn.execute(
            sa.select(chapters.c.chapter_uid, chapters.c.character_uid).where(
                chapters.c.chapter_uid.in_(list(chapter_owner))
            )
        )
    }
    if any(owners.get(c) != uid for c in chapter_owner):
        raise Conflict("다른 캐릭터에 속한 chapterUid 가 있어요")

    character_ids: dict[str, int] = {}
    for item in content["characterVersions"]:
        character_ids[item["revision"]] = await _reuse_or_insert(
            conn,
            character_versions,
            {"character_uid": uid, "revision": item["revision"]},
            {
                "slug": item.get("slug"),
                "name": item["name"],
                "tagline": item["tagline"],
                "display_order": item["displayOrder"],
                "persona": item["persona"],
            },
            item["payloadHash"],
        )
    chapter_ids: dict[tuple[uuid.UUID, str], int] = {}
    for item in content["chapterVersions"]:
        chapter_uid = _uuid(item["chapterUid"], "chapterUid")
        chapter_ids[(chapter_uid, item["revision"])] = await _reuse_or_insert(
            conn,
            chapter_versions,
            {"chapter_uid": chapter_uid, "revision": item["revision"]},
            {
                "source_chapter_revision": item["sourceChapterRevision"],
                "slug": item.get("slug"),
                "number": item["number"],
                "title": item["title"],
                "goal": item["goal"],
                "turn_limit": item.get("turnLimit"),
                "entry_stage": item["entryStage"],
                "kernel_ready": bool(item["kernelReady"]),
                "payload": item["payload"],
            },
            item["payloadHash"],
        )
    generation_ids: dict[str, int] = {}
    for item in content["generationProfiles"]:
        generation_ids[item["revision"]] = await _reuse_or_insert(
            conn,
            generation_profile_versions,
            {"revision": item["revision"]},
            {"payload": item["payload"]},
            item["payloadHash"],
        )

    material = {
        "uid": str(uid),
        "characters": sorted(character_ids.values()),
        "chapters": sorted(chapter_ids.values()),
        "generations": sorted(generation_ids.values()),
    }
    release_id = await _new_release(conn, head, head_hash, "factory-import", material, actor)
    await _copy_except(conn, head, release_id, uid)
    await conn.execute(
        sa.insert(release_characters),
        [
            {
                "release_id": release_id,
                "character_uid": uid,
                "locale": m["locale"],
                "character_version_id": character_ids[m["characterRevision"]],
                "display_order": m["displayOrder"],
            }
            for m in content["releaseCharacters"]
        ],
    )
    await conn.execute(
        sa.insert(release_chapters),
        [
            {
                "release_id": release_id,
                "character_uid": uid,
                "chapter_uid": _uuid(m["chapterUid"], "chapterUid"),
                "locale": m["locale"],
                "chapter_version_id": chapter_ids[(_uuid(m["chapterUid"], "chapterUid"), m["chapterRevision"])],
                "generation_profile_version_id": generation_ids[m["generationProfileRevision"]],
                "number": m["number"],
            }
            for m in content["releaseChapters"]
        ],
    )
    await _advance(conn, head, release_id, uid)
    return {
        "previousReleaseId": head,
        "releaseId": release_id,
        "characters": len(content["releaseCharacters"]),
        "chapters": len(content["releaseChapters"]),
    }


async def remove(conn: AsyncConnection, *, character_uid: str, actor: str) -> dict[str, Any] | None:
    """이 캐릭터를 뺀 새 발행본을 만든다. head 에 없으면 아무것도 하지 않는다. 호출한 쪽이 커밋한다."""
    uid = _uuid(character_uid, "characterUid")
    head, head_hash = await _lock_head(conn)
    present = (
        await conn.execute(
            sa.select(sa.func.count()).select_from(release_characters).where(
                release_characters.c.release_id == head, release_characters.c.character_uid == uid
            )
        )
    ).scalar_one()
    if not present:
        return None
    release_id = await _new_release(conn, head, head_hash, "factory-import-remove", {"uid": str(uid)}, actor)
    await _copy_except(conn, head, release_id, uid)
    await _advance(conn, head, release_id, uid)
    return {"previousReleaseId": head, "releaseId": release_id}

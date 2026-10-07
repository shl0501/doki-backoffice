"""Stable PostgreSQL fixtures shared by release rehearsal and acceptance."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.schema import (
    chapter_versions,
    chapters,
    character_versions,
    characters,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from app.services.validation import canonical_digest

BASE_HEAD = "release-00000000000000000000000000000009"
UNTOUCHED_CHARACTER_UID = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
UNTOUCHED_CHAPTER_UID = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


@dataclass(frozen=True, slots=True)
class Memberships:
    characters: dict[uuid.UUID, tuple[int, int]]
    chapters: dict[uuid.UUID, tuple[uuid.UUID, int, int, int]]


@dataclass(frozen=True, slots=True)
class RuntimeRunOwnership:
    user_id: str
    content_release_id: str
    snapshot_release_id: str


async def memberships(engine: AsyncEngine, release_id: str) -> Memberships:
    async with engine.connect() as connection:
        character_rows = (
            await connection.execute(
                sa.select(
                    release_characters.c.character_uid,
                    release_characters.c.character_version_id,
                    release_characters.c.display_order,
                ).where(release_characters.c.release_id == release_id)
            )
        ).all()
        chapter_rows = (
            await connection.execute(
                sa.select(
                    release_chapters.c.chapter_uid,
                    release_chapters.c.character_uid,
                    release_chapters.c.chapter_version_id,
                    release_chapters.c.generation_profile_version_id,
                    release_chapters.c.number,
                ).where(release_chapters.c.release_id == release_id)
            )
        ).all()
    return Memberships(
        {
            row.character_uid: (row.character_version_id, row.display_order)
            for row in character_rows
        },
        {
            row.chapter_uid: (
                row.character_uid,
                row.chapter_version_id,
                row.generation_profile_version_id,
                row.number,
            )
            for row in chapter_rows
        },
    )


async def runtime_run_ownership(engine: AsyncEngine, run_id: str) -> RuntimeRunOwnership:
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                sa.text(
                    "SELECT runs.user_id, runs.content_release_id, snapshots.release_id "
                    "FROM runtime.chapter_runs AS runs "
                    "JOIN runtime.run_content_snapshots AS snapshots "
                    "ON snapshots.run_id = runs.id "
                    "WHERE runs.id = :run_id"
                ),
                {"run_id": run_id},
            )
        ).one()
    return RuntimeRunOwnership(row.user_id, row.content_release_id, row.release_id)


async def seed_untouched_head(engine: AsyncEngine) -> None:
    character_projection = {
        "characterUid": str(UNTOUCHED_CHARACTER_UID),
        "characterSlug": "untouched",
        "name": "Untouched",
        "tagline": "must survive every overlay",
        "displayOrder": 99,
        "persona": {"revision": "untouched-persona-r1"},
    }
    character_hash = canonical_digest(character_projection)
    chapter_payload = {"source": "untouched-rehearsal-fixture"}
    chapter_projection = {
        "chapterUid": str(UNTOUCHED_CHAPTER_UID),
        "characterUid": str(UNTOUCHED_CHARACTER_UID),
        "sourceChapterRevision": "untouched-source-r1",
        "chapterSlug": "untouched-chapter",
        "number": 1,
        "title": "Untouched chapter",
        "goal": "Preserve this membership",
        "turnLimit": 10,
        "entryStage": "STRANGER",
        "kernelReady": True,
        "payload": chapter_payload,
    }
    chapter_hash = canonical_digest(chapter_projection)
    generation_payload = {"source": "untouched-generation"}
    generation_hash = canonical_digest(generation_payload)
    character_revision = "untouched-character-r1"
    chapter_revision = "untouched-chapter-r1"
    generation_revision = "untouched-generation-r1"
    manifest_hash = canonical_digest(
        {
            "aggregates": sorted(
                [
                    [
                        "character",
                        str(UNTOUCHED_CHARACTER_UID),
                        character_revision,
                        character_hash,
                    ],
                    [
                        "chapter",
                        str(UNTOUCHED_CHAPTER_UID),
                        chapter_revision,
                        chapter_hash,
                    ],
                    [
                        "generation_profile",
                        generation_revision,
                        generation_revision,
                        generation_hash,
                    ],
                ]
            ),
            "memberships": sorted(
                [
                    [
                        "character",
                        str(UNTOUCHED_CHARACTER_UID),
                        character_revision,
                        99,
                    ],
                    [
                        "chapter",
                        str(UNTOUCHED_CHARACTER_UID),
                        str(UNTOUCHED_CHAPTER_UID),
                        chapter_revision,
                        generation_revision,
                        1,
                        "ko",
                    ],
                ]
            ),
        }
    )
    async with engine.begin() as connection:
        await connection.execute(
            sa.insert(characters).values(character_uid=UNTOUCHED_CHARACTER_UID)
        )
        await connection.execute(
            sa.insert(chapters).values(
                chapter_uid=UNTOUCHED_CHAPTER_UID,
                character_uid=UNTOUCHED_CHARACTER_UID,
            )
        )
        character_version_id = (
            await connection.execute(
                sa.insert(character_versions)
                .values(
                    character_uid=UNTOUCHED_CHARACTER_UID,
                    revision=character_revision,
                    slug="untouched",
                    name="Untouched",
                    tagline="must survive every overlay",
                    display_order=99,
                    persona={"revision": "untouched-persona-r1"},
                    payload_hash=character_hash,
                )
                .returning(character_versions.c.id)
            )
        ).scalar_one()
        chapter_version_id = (
            await connection.execute(
                sa.insert(chapter_versions)
                .values(
                    chapter_uid=UNTOUCHED_CHAPTER_UID,
                    revision=chapter_revision,
                    source_chapter_revision="untouched-source-r1",
                    slug="untouched-chapter",
                    number=1,
                    title="Untouched chapter",
                    goal="Preserve this membership",
                    turn_limit=10,
                    entry_stage="STRANGER",
                    kernel_ready=True,
                    payload=chapter_payload,
                    payload_hash=chapter_hash,
                )
                .returning(chapter_versions.c.id)
            )
        ).scalar_one()
        generation_version_id = (
            await connection.execute(
                sa.insert(generation_profile_versions)
                .values(
                    revision=generation_revision,
                    payload=generation_payload,
                    payload_hash=generation_hash,
                )
                .returning(generation_profile_versions.c.id)
            )
        ).scalar_one()
        await connection.execute(
            sa.insert(content_releases).values(
                id=BASE_HEAD,
                manifest_hash=manifest_hash,
                published_by="rehearsal-seed",
            )
        )
        await connection.execute(
            sa.insert(release_characters).values(
                release_id=BASE_HEAD,
                character_uid=UNTOUCHED_CHARACTER_UID,
                character_version_id=character_version_id,
                display_order=99,
            )
        )
        await connection.execute(
            sa.insert(release_chapters).values(
                release_id=BASE_HEAD,
                character_uid=UNTOUCHED_CHARACTER_UID,
                chapter_uid=UNTOUCHED_CHAPTER_UID,
                chapter_version_id=chapter_version_id,
                generation_profile_version_id=generation_version_id,
                number=1,
            )
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=BASE_HEAD)
        )


__all__ = [
    "BASE_HEAD",
    "Memberships",
    "RuntimeRunOwnership",
    "UNTOUCHED_CHARACTER_UID",
    "UNTOUCHED_CHAPTER_UID",
    "memberships",
    "runtime_run_ownership",
    "seed_untouched_head",
]

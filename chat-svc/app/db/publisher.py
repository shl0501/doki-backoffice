"""Atomic immutable content overlays for validated authoring revisions."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.errors import AdminApiError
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
from app.services.canonical_content import CanonicalContentError, content_locale, declared_locale
from app.services.revisions import (
    AuthoringRevision,
    ChangeType,
    CharacterPackInvalid,
    snapshot_digest,
)

LOCK_KEY = 7_152_021_337_047_001_119
CHAPTER_TURN_LIMIT = 10


class ContentReleaseHeadConflict(AdminApiError):
    def __init__(self, expected_release_id: str, current_release_id: str | None) -> None:
        super().__init__(
            "CONTENT_RELEASE_HEAD_CONFLICT",
            "콘텐츠 릴리스가 변경되었습니다.",
            False,
            {
                "expectedReleaseId": expected_release_id,
                "currentReleaseId": current_release_id,
            },
            409,
        )


class ContentImmutableVersionConflict(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "CONTENT_IMMUTABLE_VERSION_CONFLICT",
            "불변 콘텐츠 버전이 충돌합니다.",
            False,
            {},
            409,
        )


class ContentVerifyFailed(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "CONTENT_VERIFY_FAILED",
            "콘텐츠 검증에 실패했습니다.",
            False,
            {},
            422,
        )


@dataclass(frozen=True, slots=True)
class PublicationResult:
    release_id: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class PublicationPlan:
    expected_release_id: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class ReleaseRecoverySnapshot:
    current_release_id: str | None
    successors: tuple[PublicationResult, ...]


@dataclass(frozen=True, slots=True)
class VerificationResult:
    release_id: str
    expected_manifest_hash: str
    actual_manifest_hash: str | None
    stored_manifest_hash: str | None
    complete: bool
    findings: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.findings


@dataclass(frozen=True, slots=True)
class _CharacterCandidate:
    locale: str
    character_uid: uuid.UUID
    revision: str
    slug: str | None
    name: str
    tagline: str
    display_order: int
    persona: dict[str, Any]
    payload_hash: str


@dataclass(frozen=True, slots=True)
class _GenerationCandidate:
    revision: str
    payload: dict[str, Any]
    payload_hash: str


@dataclass(frozen=True, slots=True)
class _ChapterCandidate:
    locale: str
    character_uid: uuid.UUID
    chapter_uid: uuid.UUID
    revision: str
    source_chapter_revision: str
    slug: str | None
    number: int
    title: str
    goal: str
    turn_limit: int | None
    entry_stage: str
    kernel_ready: bool
    payload: dict[str, Any]
    payload_hash: str
    generation: _GenerationCandidate


@dataclass(frozen=True, slots=True)
class _CompiledRevision:
    character: _CharacterCandidate
    chapters: tuple[_ChapterCandidate, ...]


@dataclass(frozen=True, slots=True)
class _CharacterMembership:
    character_uid: uuid.UUID
    version_id: int
    revision: str
    display_order: int
    payload_hash: str

    locale: str = "ko"

    def aggregate_material(self) -> list[object]:
        return ["character", str(self.character_uid), self.revision, self.payload_hash]

    def membership_material(self) -> list[object]:
        return ["character", str(self.character_uid), self.revision, self.display_order]


@dataclass(frozen=True, slots=True)
class _ChapterMembership:
    character_uid: uuid.UUID
    chapter_uid: uuid.UUID
    version_id: int
    revision: str
    generation_version_id: int
    generation_revision: str
    number: int
    payload_hash: str
    generation_payload_hash: str

    locale: str = "ko"

    def aggregate_material(self) -> list[object]:
        return ["chapter", str(self.chapter_uid), self.revision, self.payload_hash]

    def membership_material(self) -> list[object]:
        return [
            "chapter",
            str(self.character_uid),
            str(self.chapter_uid),
            self.revision,
            self.generation_revision,
            self.number,
            self.locale,
        ]


@dataclass(frozen=True, slots=True)
class _ReleaseProjection:
    characters: tuple[_CharacterMembership, ...]
    chapters: tuple[_ChapterMembership, ...]
    complete: bool = True

    def manifest_hash(self) -> str:
        generations = {
            (item.generation_revision, item.generation_payload_hash) for item in self.chapters
        }
        material = {
            "aggregates": sorted(
                [item.aggregate_material() for item in self.characters]
                + [item.aggregate_material() for item in self.chapters]
                + [
                    ["generation_profile", revision, revision, payload_hash]
                    for revision, payload_hash in generations
                ]
            ),
            "memberships": sorted(
                [item.membership_material() for item in self.characters]
                + [item.membership_material() for item in self.chapters]
            ),
        }
        return _canonical_hash(material)


class OverlayPublisher:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def current_head(self) -> str | None:
        async with self.engine.connect() as connection:
            return await self._head(connection)

    async def recovery_snapshot(self, expected_release_id: str) -> ReleaseRecoverySnapshot:
        async with self.engine.connect() as connection:
            limited_successors = (
                sa.select(content_releases.c.id, content_releases.c.manifest_hash)
                .where(content_releases.c.previous_release_id == expected_release_id)
                .order_by(content_releases.c.id)
                .limit(2)
                .cte("limited_successors")
            )
            row = (
                await connection.execute(
                    sa.select(
                        sa.select(content_release_head.c.release_id)
                        .where(content_release_head.c.singleton == 1)
                        .scalar_subquery()
                        .label("current_release_id"),
                        sa.select(
                            sa.func.json_agg(
                                sa.func.json_build_array(
                                    limited_successors.c.id,
                                    limited_successors.c.manifest_hash,
                                )
                            )
                        )
                        .select_from(limited_successors)
                        .scalar_subquery()
                        .label("successors"),
                    )
                )
            ).one()
        successors = tuple(
            PublicationResult(release_id, manifest_hash)
            for release_id, manifest_hash in (row.successors or ())
        )
        return ReleaseRecoverySnapshot(row.current_release_id, successors)

    async def plan(
        self,
        revision: AuthoringRevision,
        expected_release_id: str,
    ) -> PublicationPlan:
        _validate_publish_input(revision)
        compiled = _compile_revision(revision)
        _validate_compiled_scope(revision, compiled)
        async with self.engine.connect() as connection:
            actual = await self._head(connection)
            if actual != expected_release_id:
                raise ContentReleaseHeadConflict(expected_release_id, actual)
            planned = await self._planned_projection(
                connection,
                expected_release_id,
                revision,
                compiled,
                _planned_character_ids(revision, compiled),
                _planned_chapter_ids(revision, compiled),
            )
        return PublicationPlan(expected_release_id, planned.manifest_hash())

    async def publish(
        self,
        revision: AuthoringRevision,
        expected_release_id: str,
        actor_id: str,
        *,
        planned_manifest_hash: str,
    ) -> PublicationResult:
        _validate_publish_input(revision)
        compiled = _compile_revision(revision)
        _validate_compiled_scope(revision, compiled)
        async with self.engine.begin() as connection:
            await connection.execute(
                sa.text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": LOCK_KEY},
            )
            actual = await self._head(connection, for_update=True)
            if actual != expected_release_id:
                raise ContentReleaseHeadConflict(expected_release_id, actual)

            planned = await self._planned_projection(
                connection,
                expected_release_id,
                revision,
                compiled,
                _planned_character_ids(revision, compiled),
                _planned_chapter_ids(revision, compiled),
            )
            manifest_hash = planned.manifest_hash()
            if manifest_hash != planned_manifest_hash:
                raise ContentVerifyFailed()
            character_versions_by_uid, chapter_versions_by_uid = await self._versions(
                connection, revision, compiled
            )
            release_id = f"release-{uuid.uuid4().hex}"
            await connection.execute(
                sa.insert(content_releases).values(
                    id=release_id,
                    previous_release_id=expected_release_id,
                    manifest_hash=manifest_hash,
                    published_by=actor_id,
                )
            )
            await self._copy_memberships(connection, expected_release_id, release_id)
            await self._replace_scope(
                connection,
                release_id,
                revision,
                compiled,
                character_versions_by_uid,
                chapter_versions_by_uid,
            )
            written = await self._projection(connection, release_id)
            if not written.complete or written.manifest_hash() != manifest_hash:
                raise ContentVerifyFailed()
            advanced = await connection.execute(
                sa.update(content_release_head)
                .where(
                    content_release_head.c.singleton == 1,
                    content_release_head.c.release_id == expected_release_id,
                )
                .values(release_id=release_id)
            )
            if advanced.rowcount != 1:
                current = await self._head(connection)
                raise ContentReleaseHeadConflict(expected_release_id, current)
            return PublicationResult(release_id, manifest_hash)

    async def verify(self, release_id: str, expected_manifest_hash: str) -> VerificationResult:
        findings: list[str] = []
        async with self.engine.connect() as connection:
            stored = (
                await connection.execute(
                    sa.select(content_releases.c.manifest_hash).where(
                        content_releases.c.id == release_id
                    )
                )
            ).scalar_one_or_none()
            try:
                projection = await self._projection(connection, release_id)
            except ContentVerifyFailed:
                projection = None
                findings.append("IMMUTABLE_PAYLOAD_HASH_MISMATCH")
        actual = None if projection is None else projection.manifest_hash()
        complete = stored is not None and projection is not None and projection.complete
        if stored is None:
            findings.append("RELEASE_NOT_FOUND")
        if not complete:
            findings.append("INCOMPLETE_FK_PROJECTION")
        if stored is not None and actual != stored:
            findings.append("STORED_MANIFEST_MISMATCH")
        if actual != expected_manifest_hash:
            findings.append("EXPECTED_MANIFEST_MISMATCH")
        return VerificationResult(
            release_id=release_id,
            expected_manifest_hash=expected_manifest_hash,
            actual_manifest_hash=actual,
            stored_manifest_hash=stored,
            complete=complete,
            findings=tuple(dict.fromkeys(findings)),
        )

    @staticmethod
    async def _head(connection: AsyncConnection, *, for_update: bool = False) -> str | None:
        query = sa.select(content_release_head.c.release_id).where(
            content_release_head.c.singleton == 1
        )
        if for_update:
            query = query.with_for_update()
        return (await connection.execute(query)).scalar_one_or_none()

    async def _versions(
        self,
        connection: AsyncConnection,
        revision: AuthoringRevision,
        compiled: _CompiledRevision,
    ) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, tuple[int, int]]]:
        scoped_chapters = _scoped_chapters(revision, compiled)
        include_character = _includes_character(revision)
        if include_character:
            await connection.execute(
                pg_insert(characters)
                .values(character_uid=compiled.character.character_uid)
                .on_conflict_do_nothing(index_elements=[characters.c.character_uid])
            )
        if scoped_chapters:
            await connection.execute(
                pg_insert(characters)
                .values(character_uid=compiled.character.character_uid)
                .on_conflict_do_nothing(index_elements=[characters.c.character_uid])
            )
            await connection.execute(
                pg_insert(chapters)
                .values(
                    [
                        {
                            "chapter_uid": item.chapter_uid,
                            "character_uid": item.character_uid,
                        }
                        for item in scoped_chapters.values()
                    ]
                )
                .on_conflict_do_nothing(index_elements=[chapters.c.chapter_uid])
            )
            owners = {
                row.chapter_uid: row.character_uid
                for row in (
                    await connection.execute(
                        sa.select(chapters.c.chapter_uid, chapters.c.character_uid).where(
                            chapters.c.chapter_uid.in_(scoped_chapters)
                        )
                    )
                )
            }
            if any(owners.get(uid) != item.character_uid for uid, item in scoped_chapters.items()):
                raise ContentImmutableVersionConflict()

        character_ids: dict[uuid.UUID, int] = {}
        if include_character:
            candidate = compiled.character
            character_ids[candidate.character_uid] = await self._reuse_or_insert_character(
                connection, candidate
            )
        chapter_ids: dict[uuid.UUID, tuple[int, int]] = {}
        generation_ids: dict[str, tuple[int, str]] = {}
        for candidate in scoped_chapters.values():
            generation_entry = generation_ids.get(candidate.generation.revision)
            if generation_entry is None:
                generation_id = await self._reuse_or_insert_generation(
                    connection, candidate.generation
                )
                generation_ids[candidate.generation.revision] = (
                    generation_id,
                    candidate.generation.payload_hash,
                )
            else:
                generation_id, payload_hash = generation_entry
                if payload_hash != candidate.generation.payload_hash:
                    raise ContentImmutableVersionConflict()
            chapter_id = await self._reuse_or_insert_chapter(connection, candidate)
            chapter_ids[candidate.chapter_uid] = (chapter_id, generation_id)
        return character_ids, chapter_ids

    @staticmethod
    async def _reuse_or_insert_character(
        connection: AsyncConnection, candidate: _CharacterCandidate
    ) -> int:
        inserted = (
            await connection.execute(
                pg_insert(character_versions)
                .values(
                    character_uid=candidate.character_uid,
                    revision=candidate.revision,
                    slug=candidate.slug,
                    name=candidate.name,
                    tagline=candidate.tagline,
                    display_order=candidate.display_order,
                    persona=candidate.persona,
                    payload_hash=candidate.payload_hash,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        character_versions.c.character_uid,
                        character_versions.c.revision,
                    ]
                )
                .returning(character_versions.c.id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            return int(inserted)
        row = (
            (
                await connection.execute(
                    sa.select(character_versions).where(
                        character_versions.c.character_uid == candidate.character_uid,
                        character_versions.c.revision == candidate.revision,
                    )
                )
            )
            .mappings()
            .one()
        )
        actual_hash = _canonical_hash(
            {
                "characterUid": str(row["character_uid"]),
                "characterSlug": row["slug"],
                "name": row["name"],
                "tagline": row["tagline"],
                "displayOrder": row["display_order"],
                "persona": row["persona"],
            }
        )
        if row["payload_hash"] != candidate.payload_hash or actual_hash != candidate.payload_hash:
            raise ContentImmutableVersionConflict()
        return int(row["id"])

    @staticmethod
    async def _reuse_or_insert_chapter(
        connection: AsyncConnection, candidate: _ChapterCandidate
    ) -> int:
        inserted = (
            await connection.execute(
                pg_insert(chapter_versions)
                .values(
                    chapter_uid=candidate.chapter_uid,
                    revision=candidate.revision,
                    source_chapter_revision=candidate.source_chapter_revision,
                    slug=candidate.slug,
                    number=candidate.number,
                    title=candidate.title,
                    goal=candidate.goal,
                    turn_limit=candidate.turn_limit,
                    entry_stage=candidate.entry_stage,
                    kernel_ready=candidate.kernel_ready,
                    payload=candidate.payload,
                    payload_hash=candidate.payload_hash,
                )
                .on_conflict_do_nothing(
                    index_elements=[chapter_versions.c.chapter_uid, chapter_versions.c.revision]
                )
                .returning(chapter_versions.c.id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            return int(inserted)
        row = (
            (
                await connection.execute(
                    sa.select(chapter_versions).where(
                        chapter_versions.c.chapter_uid == candidate.chapter_uid,
                        chapter_versions.c.revision == candidate.revision,
                    )
                )
            )
            .mappings()
            .one()
        )
        actual_hash = _canonical_hash(
            {
                "chapterUid": str(row["chapter_uid"]),
                "characterUid": str(candidate.character_uid),
                "sourceChapterRevision": row["source_chapter_revision"],
                "chapterSlug": row["slug"],
                "number": row["number"],
                "title": row["title"],
                "goal": row["goal"],
                "turnLimit": row["turn_limit"],
                "entryStage": row["entry_stage"],
                "kernelReady": row["kernel_ready"],
                "payload": row["payload"],
            }
        )
        if row["payload_hash"] != candidate.payload_hash or actual_hash != candidate.payload_hash:
            raise ContentImmutableVersionConflict()
        return int(row["id"])

    @staticmethod
    async def _reuse_or_insert_generation(
        connection: AsyncConnection, candidate: _GenerationCandidate
    ) -> int:
        inserted = (
            await connection.execute(
                pg_insert(generation_profile_versions)
                .values(
                    revision=candidate.revision,
                    payload=candidate.payload,
                    payload_hash=candidate.payload_hash,
                )
                .on_conflict_do_nothing(index_elements=[generation_profile_versions.c.revision])
                .returning(generation_profile_versions.c.id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            return int(inserted)
        row = (
            (
                await connection.execute(
                    sa.select(generation_profile_versions).where(
                        generation_profile_versions.c.revision == candidate.revision
                    )
                )
            )
            .mappings()
            .one()
        )
        if (
            row["payload_hash"] != candidate.payload_hash
            or _canonical_hash(row["payload"]) != candidate.payload_hash
        ):
            raise ContentImmutableVersionConflict()
        return int(row["id"])

    async def _planned_projection(
        self,
        connection: AsyncConnection,
        head: str,
        revision: AuthoringRevision,
        compiled: _CompiledRevision,
        character_ids: Mapping[uuid.UUID, int],
        chapter_ids: Mapping[uuid.UUID, tuple[int, int]],
    ) -> _ReleaseProjection:
        base = await self._projection(connection, head)
        characters_by_uid = {(item.character_uid, item.locale): item for item in base.characters}
        character_key = (compiled.character.character_uid, compiled.character.locale)
        chapters_by_uid = {(item.chapter_uid, item.locale): item for item in base.chapters}
        requires_existing_chapters = (
            revision.scope.kind
            in {
                ChangeType.CHAPTER_REVISION,
                ChangeType.QUEST_REVISION,
            }
            and not revision.scope.quest_changed
        )
        if revision.scope.kind is ChangeType.INITIAL_CHARACTER:
            if character_key in characters_by_uid:
                raise ContentImmutableVersionConflict()
            characters_by_uid[character_key] = _character_membership(
                compiled.character,
                character_ids[compiled.character.character_uid],
            )
        elif revision.scope.kind is ChangeType.CHARACTER_REVISION or (
            revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed
        ):
            if character_key not in characters_by_uid and not (
                revision.scope.quest_changed
                and any(
                    uid == compiled.character.character_uid for uid, _locale in characters_by_uid
                )
            ):
                raise ContentVerifyFailed()
            characters_by_uid[character_key] = _character_membership(
                compiled.character,
                character_ids[compiled.character.character_uid],
            )
        if revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed:
            chapters_by_uid = {
                chapter_uid: item
                for chapter_uid, item in chapters_by_uid.items()
                if (item.character_uid, item.locale) != character_key
            }
        for candidate in compiled.chapters:
            if candidate.chapter_uid not in chapter_ids:
                continue
            if (
                requires_existing_chapters
                and (candidate.chapter_uid, candidate.locale) not in chapters_by_uid
            ):
                raise ContentVerifyFailed()
            chapter_id, generation_id = chapter_ids[candidate.chapter_uid]
            chapters_by_uid[candidate.chapter_uid, candidate.locale] = _chapter_membership(
                candidate, chapter_id, generation_id
            )
        return _ReleaseProjection(
            tuple(
                sorted(
                    characters_by_uid.values(),
                    key=lambda item: (str(item.character_uid), item.locale),
                )
            ),
            tuple(
                sorted(
                    chapters_by_uid.values(), key=lambda item: (str(item.chapter_uid), item.locale)
                )
            ),
        )

    @staticmethod
    async def _copy_memberships(
        connection: AsyncConnection, source_release_id: str, target_release_id: str
    ) -> None:
        await connection.execute(
            sa.insert(release_characters).from_select(
                ["release_id", "character_uid", "locale", "character_version_id", "display_order"],
                sa.select(
                    sa.literal(target_release_id),
                    release_characters.c.character_uid,
                    release_characters.c.locale,
                    release_characters.c.character_version_id,
                    release_characters.c.display_order,
                ).where(release_characters.c.release_id == source_release_id),
            )
        )
        await connection.execute(
            sa.insert(release_chapters).from_select(
                [
                    "release_id",
                    "character_uid",
                    "chapter_uid",
                    "locale",
                    "chapter_version_id",
                    "generation_profile_version_id",
                    "number",
                ],
                sa.select(
                    sa.literal(target_release_id),
                    release_chapters.c.character_uid,
                    release_chapters.c.chapter_uid,
                    release_chapters.c.locale,
                    release_chapters.c.chapter_version_id,
                    release_chapters.c.generation_profile_version_id,
                    release_chapters.c.number,
                ).where(release_chapters.c.release_id == source_release_id),
            )
        )

    @staticmethod
    async def _replace_scope(
        connection: AsyncConnection,
        release_id: str,
        revision: AuthoringRevision,
        compiled: _CompiledRevision,
        character_ids: Mapping[uuid.UUID, int],
        chapter_ids: Mapping[uuid.UUID, tuple[int, int]],
    ) -> None:
        character = compiled.character
        if revision.scope.kind is ChangeType.INITIAL_CHARACTER:
            await connection.execute(
                sa.insert(release_characters).values(
                    release_id=release_id,
                    character_uid=character.character_uid,
                    locale=character.locale,
                    character_version_id=character_ids[character.character_uid],
                    display_order=character.display_order,
                )
            )
        elif revision.scope.kind is ChangeType.CHARACTER_REVISION or (
            revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed
        ):
            await connection.execute(
                pg_insert(release_characters)
                .values(
                    release_id=release_id,
                    character_uid=character.character_uid,
                    locale=character.locale,
                    character_version_id=character_ids[character.character_uid],
                    display_order=character.display_order,
                )
                .on_conflict_do_update(
                    index_elements=[
                        release_characters.c.release_id,
                        release_characters.c.character_uid,
                        release_characters.c.locale,
                    ],
                    set_={
                        "character_version_id": character_ids[character.character_uid],
                        "display_order": character.display_order,
                    },
                )
            )
        scoped = [item for item in compiled.chapters if item.chapter_uid in chapter_ids]
        if revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed:
            await connection.execute(
                sa.delete(release_chapters).where(
                    release_chapters.c.release_id == release_id,
                    release_chapters.c.character_uid == character.character_uid,
                    release_chapters.c.locale == character.locale,
                )
            )
        elif revision.scope.kind is not ChangeType.INITIAL_CHARACTER and scoped:
            await connection.execute(
                sa.delete(release_chapters).where(
                    release_chapters.c.release_id == release_id,
                    release_chapters.c.character_uid == character.character_uid,
                    release_chapters.c.locale == character.locale,
                    release_chapters.c.chapter_uid.in_([item.chapter_uid for item in scoped]),
                )
            )
        if scoped:
            await connection.execute(
                sa.insert(release_chapters).values(
                    [
                        {
                            "release_id": release_id,
                            "character_uid": item.character_uid,
                            "chapter_uid": item.chapter_uid,
                            "locale": item.locale,
                            "chapter_version_id": chapter_ids[item.chapter_uid][0],
                            "generation_profile_version_id": chapter_ids[item.chapter_uid][1],
                            "number": item.number,
                        }
                        for item in scoped
                    ]
                )
            )

    @staticmethod
    async def _projection(connection: AsyncConnection, release_id: str) -> _ReleaseProjection:
        raw_character_count = (
            await connection.execute(
                sa.select(sa.func.count())
                .select_from(release_characters)
                .where(release_characters.c.release_id == release_id)
            )
        ).scalar_one()
        character_rows = (
            (
                await connection.execute(
                    sa.select(
                        release_characters.c.character_uid,
                        release_characters.c.locale,
                        release_characters.c.character_version_id,
                        release_characters.c.display_order,
                        character_versions.c.revision,
                        character_versions.c.slug,
                        character_versions.c.name,
                        character_versions.c.tagline,
                        character_versions.c.persona,
                        character_versions.c.payload_hash,
                    )
                    .select_from(
                        release_characters.join(
                            character_versions,
                            release_characters.c.character_version_id == character_versions.c.id,
                        )
                    )
                    .where(release_characters.c.release_id == release_id)
                )
            )
            .mappings()
            .all()
        )
        characters_projection: list[_CharacterMembership] = []
        for row in character_rows:
            actual_hash = _canonical_hash(
                {
                    "characterUid": str(row["character_uid"]),
                    "characterSlug": row["slug"],
                    "name": row["name"],
                    "tagline": row["tagline"],
                    "displayOrder": row["display_order"],
                    "persona": row["persona"],
                }
            )
            if actual_hash != row["payload_hash"]:
                raise ContentVerifyFailed()
            characters_projection.append(
                _CharacterMembership(
                    row["character_uid"],
                    int(row["character_version_id"]),
                    row["revision"],
                    row["display_order"],
                    row["payload_hash"],
                    row["locale"],
                )
            )

        raw_chapter_count = (
            await connection.execute(
                sa.select(sa.func.count())
                .select_from(release_chapters)
                .where(release_chapters.c.release_id == release_id)
            )
        ).scalar_one()
        chapter_rows = (
            (
                await connection.execute(
                    sa.select(
                        release_chapters.c.character_uid,
                        release_chapters.c.locale,
                        release_chapters.c.chapter_uid,
                        release_chapters.c.chapter_version_id,
                        release_chapters.c.generation_profile_version_id,
                        release_chapters.c.number,
                        chapter_versions.c.revision,
                        chapter_versions.c.source_chapter_revision,
                        chapter_versions.c.slug,
                        chapter_versions.c.title,
                        chapter_versions.c.goal,
                        chapter_versions.c.turn_limit,
                        chapter_versions.c.entry_stage,
                        chapter_versions.c.kernel_ready,
                        chapter_versions.c.payload,
                        chapter_versions.c.payload_hash,
                        generation_profile_versions.c.revision.label("generation_revision"),
                        generation_profile_versions.c.payload.label("generation_payload"),
                        generation_profile_versions.c.payload_hash.label("generation_payload_hash"),
                    )
                    .select_from(
                        release_chapters.join(
                            release_characters,
                            sa.and_(
                                release_characters.c.release_id == release_chapters.c.release_id,
                                release_characters.c.character_uid
                                == release_chapters.c.character_uid,
                                release_characters.c.locale == release_chapters.c.locale,
                            ),
                        )
                        .join(
                            chapters,
                            sa.and_(
                                chapters.c.chapter_uid == release_chapters.c.chapter_uid,
                                chapters.c.character_uid == release_chapters.c.character_uid,
                            ),
                        )
                        .join(
                            chapter_versions,
                            sa.and_(
                                chapter_versions.c.id == release_chapters.c.chapter_version_id,
                                chapter_versions.c.chapter_uid == release_chapters.c.chapter_uid,
                                chapter_versions.c.number == release_chapters.c.number,
                            ),
                        )
                        .join(
                            generation_profile_versions,
                            generation_profile_versions.c.id
                            == release_chapters.c.generation_profile_version_id,
                        )
                    )
                    .where(release_chapters.c.release_id == release_id)
                )
            )
            .mappings()
            .all()
        )
        chapters_projection: list[_ChapterMembership] = []
        for row in chapter_rows:
            chapter_hash = _canonical_hash(
                {
                    "chapterUid": str(row["chapter_uid"]),
                    "characterUid": str(row["character_uid"]),
                    "sourceChapterRevision": row["source_chapter_revision"],
                    "chapterSlug": row["slug"],
                    "number": row["number"],
                    "title": row["title"],
                    "goal": row["goal"],
                    "turnLimit": row["turn_limit"],
                    "entryStage": row["entry_stage"],
                    "kernelReady": row["kernel_ready"],
                    "payload": row["payload"],
                }
            )
            generation_hash = _canonical_hash(row["generation_payload"])
            if (
                chapter_hash != row["payload_hash"]
                or generation_hash != row["generation_payload_hash"]
            ):
                raise ContentVerifyFailed()
            chapters_projection.append(
                _ChapterMembership(
                    row["character_uid"],
                    row["chapter_uid"],
                    int(row["chapter_version_id"]),
                    row["revision"],
                    int(row["generation_profile_version_id"]),
                    row["generation_revision"],
                    row["number"],
                    row["payload_hash"],
                    row["generation_payload_hash"],
                    row["locale"],
                )
            )
        complete = raw_character_count == len(character_rows) and raw_chapter_count == len(
            chapter_rows
        )
        return _ReleaseProjection(
            tuple(characters_projection), tuple(chapters_projection), complete=complete
        )


def _compile_revision(revision: AuthoringRevision) -> _CompiledRevision:
    try:
        documents = {item.key: item.body for item in revision.documents}
        quest = documents[_key("QUEST", "main")]
        persona = documents[_key("PERSONA", "character")]
        character_uid = _uuid(quest["characterUid"])
        display = _mapping(quest["display"])
        display_order = display["order"]
        if type(display_order) is not int:
            raise ValueError
        locale = quest.get("locale", "ko")
        quest_revision = _text(quest["questRevision"])
        persona_revision = _text(quest["personaRevision"])
        character_revision = _aggregate_revision(
            (("quest", quest_revision), ("persona", persona_revision))
        )
        character_payload = {
            "characterUid": str(character_uid),
            "characterSlug": quest.get("characterSlug"),
            "name": _text(display["name"]),
            "tagline": _text(display["tagline"]),
            "displayOrder": display_order,
            "persona": persona,
        }
        character = _CharacterCandidate(
            locale=locale,
            character_uid=character_uid,
            revision=character_revision,
            slug=quest.get("characterSlug"),
            name=character_payload["name"],
            tagline=character_payload["tagline"],
            display_order=display_order,
            persona=persona,
            payload_hash=_canonical_hash(character_payload),
        )
        bindings = quest["chapters"]
        if not isinstance(bindings, list) or not bindings:
            raise ValueError
        chapter_candidates: list[_ChapterCandidate] = []
        for index, raw_binding in enumerate(bindings, 1):
            binding = _mapping(raw_binding)
            chapter_uid = _uuid(binding["chapterUid"])
            definition = _mapping(documents[_key("CHAPTER_DEFINITION", str(chapter_uid))])
            profile = documents[_key("RELATIONSHIP_PROFILE", str(chapter_uid))]
            bundle = documents[_key("SPLIT_PROMPT_BUNDLE", str(chapter_uid))]
            generation_payload = documents[_key("GENERATION_PROFILE", str(chapter_uid))]
            source_chapter_revision = _text(definition["chapterRevision"])
            scene = _mapping(definition["scene"])
            runtime = _mapping(definition["runtime"])
            default_asset_revision = _text(scene["chapterAssetRevision"])
            assets = {
                _text(body["chapterAssetId"]): body
                for key, body in documents.items()
                if key.document_type == "CHAPTER_ASSET"
                and key.document_key.startswith(f"{chapter_uid}:")
            }
            default_asset = assets[default_asset_revision]
            backgrounds_value = scene.get("backgrounds", {})
            backgrounds = _mapping(backgrounds_value)
            background_assets = {
                _text(name): assets[_text(asset_revision)]
                for name, asset_revision in backgrounds.items()
            }
            profile_revision = _text(binding["profileRevision"])
            bundle_revision = _text(definition["splitPromptBundleRevision"])
            chapter_sources = {
                ("quest", quest_revision),
                ("relationship_profile", profile_revision),
                ("chapter_definition", source_chapter_revision),
                ("chapter_asset", default_asset_revision),
                ("split_prompt_bundle", bundle_revision),
                *[("chapter_asset", _text(value)) for value in backgrounds.values()],
            }
            chapter_payload = {
                "relationshipProfile": profile,
                "chapterDefinition": definition,
                "chapterAsset": default_asset,
                "activities": {},
                "splitPromptBundle": bundle,
                "requiredPredecessorUids": [
                    str(_uuid(previous["chapterUid"])) for previous in bindings[: index - 1]
                ],
                "backgroundAssets": background_assets,
            }
            mode = runtime.get("mode", "CHAPTER")
            chapter_projection = {
                "chapterUid": str(chapter_uid),
                "characterUid": str(character_uid),
                "sourceChapterRevision": source_chapter_revision,
                "chapterSlug": binding.get("chapterSlug"),
                "number": index,
                "title": _text(_mapping(definition["display"])["title"]),
                "goal": _text(_mapping(definition["display"])["goalSummary"]),
                "turnLimit": None if mode == "FREE_CHAT" else CHAPTER_TURN_LIMIT,
                "entryStage": _text(runtime["entryStage"]),
                "kernelReady": _mapping(definition["display"])["kernelReady"],
                "payload": chapter_payload,
            }
            frame_revision = _text(
                _mapping(generation_payload["promptFrame"])["promptFrameRevision"]
            )
            config_revisions = [
                _text(_mapping(value)["configVersion"])
                for value in _mapping(generation_payload["modelConfigs"]).values()
            ]
            generation_sources = {
                ("prompt_frame", frame_revision),
                ("split_prompt_bundle", bundle_revision),
                *[("model_config", value) for value in config_revisions],
            }
            generation = _GenerationCandidate(
                revision=_aggregate_revision(generation_sources),
                payload=generation_payload,
                payload_hash=_canonical_hash(generation_payload),
            )
            chapter_candidates.append(
                _ChapterCandidate(
                    locale=locale,
                    character_uid=character_uid,
                    chapter_uid=chapter_uid,
                    revision=_aggregate_revision(chapter_sources),
                    source_chapter_revision=source_chapter_revision,
                    slug=binding.get("chapterSlug"),
                    number=index,
                    title=chapter_projection["title"],
                    goal=chapter_projection["goal"],
                    turn_limit=chapter_projection["turnLimit"],
                    entry_stage=chapter_projection["entryStage"],
                    kernel_ready=bool(chapter_projection["kernelReady"]),
                    payload=chapter_payload,
                    payload_hash=_canonical_hash(chapter_projection),
                    generation=generation,
                )
            )
        return _CompiledRevision(character, tuple(chapter_candidates))
    except (KeyError, TypeError, ValueError):
        raise CharacterPackInvalid("revision") from None


def _validate_publish_input(revision: AuthoringRevision) -> None:
    document_keys = [document.key for document in revision.documents]
    valid_lineage = (
        revision.previous_revision_id is None
        if revision.change_type is ChangeType.INITIAL_CHARACTER
        else revision.previous_revision_id is not None
    )
    if (
        revision.validation_state != "VALIDATED"
        or revision.change_type is not revision.scope.kind
        or not valid_lineage
        or len(set(document_keys)) != len(document_keys)
        or snapshot_digest(revision.documents) != revision.snapshot_digest
    ):
        raise CharacterPackInvalid("revision")
    try:
        quest = next(d.body for d in revision.documents if d.key == _key("QUEST", "main"))
        locale = content_locale(quest, "QUEST")
        for document in revision.documents:
            body = document.body
            if document.key.document_type == "GENERATION_PROFILE":
                body = _mapping(body["promptFrame"])
            declared = declared_locale(body, document.key.document_type)
            if declared is not None and declared != locale:
                raise CharacterPackInvalid("locale")
        if any(
            _canonical_hash(document.body) != document.body_sha256
            for document in revision.documents
        ):
            raise CharacterPackInvalid("revision")
    except (CanonicalContentError, KeyError, StopIteration, TypeError, ValueError):
        raise CharacterPackInvalid("revision") from None


def _validate_compiled_scope(revision: AuthoringRevision, compiled: _CompiledRevision) -> None:
    scope = revision.scope
    chapter_uids = {chapter.chapter_uid for chapter in compiled.chapters}
    scoped_uids = set(scope.chapter_uids)
    valid = (
        scoped_uids <= chapter_uids
        and len(scoped_uids) == len(scope.chapter_uids)
        and len(chapter_uids) == len(compiled.chapters)
    )
    if scope.kind is ChangeType.INITIAL_CHARACTER:
        valid = (
            valid
            and scope.character_changed
            and scope.quest_changed
            and scoped_uids == chapter_uids
            and revision.target_key is None
        )
    elif scope.kind is ChangeType.CHARACTER_REVISION:
        valid = (
            valid
            and scope.character_changed
            and not scope.quest_changed
            and not scoped_uids
            and revision.target_key is None
        )
    elif scope.kind is ChangeType.CHAPTER_REVISION:
        valid = (
            valid
            and not scope.character_changed
            and not scope.quest_changed
            and len(scoped_uids) == 1
            and revision.target_key == str(scope.chapter_uids[0])
        )
    elif scope.kind is ChangeType.QUEST_REVISION:
        valid = (
            valid
            and (not scope.character_changed or scope.quest_changed)
            and bool(scoped_uids)
            and revision.target_key == "main"
            and (scoped_uids == chapter_uids if scope.quest_changed else len(scoped_uids) > 1)
        )
    if not valid:
        raise CharacterPackInvalid("revision")


def _includes_character(revision: AuthoringRevision) -> bool:
    return (
        revision.scope.kind is ChangeType.INITIAL_CHARACTER
        or (revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed)
        or (
            revision.scope.kind is ChangeType.CHARACTER_REVISION
            and revision.scope.character_changed
        )
    )


def _scoped_chapters(
    revision: AuthoringRevision,
    compiled: _CompiledRevision,
) -> dict[uuid.UUID, _ChapterCandidate]:
    replace_all = revision.scope.kind is ChangeType.INITIAL_CHARACTER or (
        revision.scope.kind is ChangeType.QUEST_REVISION and revision.scope.quest_changed
    )
    return {
        item.chapter_uid: item
        for item in compiled.chapters
        if replace_all or item.chapter_uid in revision.scope.chapter_uids
    }


def _planned_character_ids(
    revision: AuthoringRevision,
    compiled: _CompiledRevision,
) -> dict[uuid.UUID, int]:
    return {compiled.character.character_uid: 0} if _includes_character(revision) else {}


def _planned_chapter_ids(
    revision: AuthoringRevision,
    compiled: _CompiledRevision,
) -> dict[uuid.UUID, tuple[int, int]]:
    return {chapter_uid: (0, 0) for chapter_uid in _scoped_chapters(revision, compiled)}


def _character_membership(candidate: _CharacterCandidate, version_id: int) -> _CharacterMembership:
    return _CharacterMembership(
        candidate.character_uid,
        version_id,
        candidate.revision,
        candidate.display_order,
        candidate.payload_hash,
        candidate.locale,
    )


def _chapter_membership(
    candidate: _ChapterCandidate, version_id: int, generation_version_id: int
) -> _ChapterMembership:
    return _ChapterMembership(
        candidate.character_uid,
        candidate.chapter_uid,
        version_id,
        candidate.revision,
        generation_version_id,
        candidate.generation.revision,
        candidate.number,
        candidate.payload_hash,
        candidate.generation.payload_hash,
        candidate.locale,
    )


def _key(document_type: str, document_key: str):
    from app.domain.authoring import DocumentKey

    return DocumentKey(document_type, document_key)


def _mapping(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _uuid(value: object) -> uuid.UUID:
    if not isinstance(value, str):
        raise TypeError
    parsed = uuid.UUID(value)
    if str(parsed) != value:
        raise ValueError
    return parsed


def _aggregate_revision(sources) -> str:
    return _canonical_hash({"sources": sorted([list(item) for item in set(sources)])})


def _canonical_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = [
    "ContentImmutableVersionConflict",
    "ContentReleaseHeadConflict",
    "ContentVerifyFailed",
    "OverlayPublisher",
    "PublicationPlan",
    "PublicationResult",
    "VerificationResult",
]

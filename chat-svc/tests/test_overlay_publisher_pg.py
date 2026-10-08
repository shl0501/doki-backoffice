from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.publisher import (
    ContentImmutableVersionConflict,
    ContentReleaseHeadConflict,
    ContentVerifyFailed,
    OverlayPublisher,
)
from app.db.schema import (
    chapter_versions,
    chapters,
    character_versions,
    characters,
    content_metadata,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from app.domain.authoring import DocumentKey
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    CharacterPackInvalid,
    RevisionDocument,
    snapshot_digest,
)

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]

HEAD = "release-11111111111111111111111111111111"
EXISTING_CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
EXISTING_CHAPTER_UID = uuid.UUID("22222222-2222-4222-8222-222222222222")
NEW_CHARACTER_UID = uuid.UUID("33333333-3333-4333-8333-333333333333")
NEW_CHAPTER_UID = uuid.UUID("44444444-4444-4444-8444-444444444444")
SECOND_CHAPTER_UID = uuid.UUID("55555555-5555-4555-8555-555555555555")
OTHER_CHARACTER_UID = uuid.UUID("66666666-6666-4666-8666-666666666666")
OTHER_CHAPTER_UID = uuid.UUID("77777777-7777-4777-8777-777777777777")


def _digest(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _document(document_type: str, document_key: str, body: dict) -> RevisionDocument:
    return RevisionDocument(DocumentKey(document_type, document_key), body, _digest(body))


def _initial_revision() -> AuthoringRevision:
    quest = {
        "questRevision": "new-quest-r1",
        "characterUid": str(NEW_CHARACTER_UID),
        "characterSlug": "new-character",
        "display": {"name": "New", "tagline": "new tagline", "order": 20},
        "personaRevision": "new-persona-r1",
        "chapters": [
            {
                "chapterUid": str(NEW_CHAPTER_UID),
                "chapterSlug": "new-chapter",
                "chapterRevision": "new-chapter-r1",
                "profileRevision": "new-profile-r1",
            }
        ],
    }
    definition = {
        "chapterRevision": "new-chapter-r1",
        "chapterId": "new-chapter",
        "display": {"title": "New chapter", "goalSummary": "Goal", "kernelReady": True},
        "scene": {"chapterAssetRevision": "new-asset-r1", "activityRevision": None},
        "runtime": {"entryStage": "STRANGER", "turnLimit": 30},
        "splitPromptBundleRevision": "new-bundle-r1",
    }
    generation = {
        "promptFrame": {"promptFrameRevision": "frame-r1"},
        "promptRoles": {"dialogue": {"promptVersion": "dialogue-r1"}},
        "modelConfigs": {"dialogue": {"configVersion": "model-r1"}},
    }
    documents = tuple(
        sorted(
            (
                _document("QUEST", "main", quest),
                _document("PERSONA", "character", {"revision": "new-persona-r1"}),
                _document("CHAPTER_DEFINITION", str(NEW_CHAPTER_UID), definition),
                _document(
                    "RELATIONSHIP_PROFILE",
                    str(NEW_CHAPTER_UID),
                    {"revision": "new-profile-r1"},
                ),
                _document(
                    "CHAPTER_ASSET",
                    f"{NEW_CHAPTER_UID}:default",
                    {"chapterAssetId": "new-asset-r1"},
                ),
                _document(
                    "SPLIT_PROMPT_BUNDLE",
                    str(NEW_CHAPTER_UID),
                    {"splitPromptBundleRevision": "new-bundle-r1"},
                ),
                _document("GENERATION_PROFILE", str(NEW_CHAPTER_UID), generation),
            ),
            key=lambda item: (item.key.document_type, item.key.document_key),
        )
    )
    return AuthoringRevision(
        id="revision-new-r1",
        project_id="project-new",
        revision_number=1,
        previous_revision_id=None,
        change_type=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        snapshot_digest=snapshot_digest(documents),
        validation_state="VALIDATED",
        validation_report=None,
        created_by="author",
        documents=documents,
        scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, (NEW_CHAPTER_UID,), True),
    )


def _existing_revision(change_type: ChangeType) -> AuthoringRevision:
    quest_revision = (
        "existing-quest-r2" if change_type is ChangeType.QUEST_REVISION else "existing-quest-r1"
    )
    persona_revision = (
        "existing-persona-r2"
        if change_type is ChangeType.CHARACTER_REVISION
        else "existing-persona-r1"
    )
    chapter_revision = (
        "existing-source-r2"
        if change_type in {ChangeType.CHAPTER_REVISION, ChangeType.QUEST_REVISION}
        else "existing-source-r1"
    )
    profile_revision = (
        "existing-profile-r2"
        if change_type in {ChangeType.CHAPTER_REVISION, ChangeType.QUEST_REVISION}
        else "existing-profile-r1"
    )
    quest = {
        "questRevision": quest_revision,
        "characterUid": str(EXISTING_CHARACTER_UID),
        "characterSlug": "existing",
        "display": {
            "name": "Existing revised"
            if change_type is ChangeType.CHARACTER_REVISION
            else "Existing",
            "tagline": "existing tagline",
            "order": 10,
        },
        "personaRevision": persona_revision,
        "chapters": [
            {
                "chapterUid": str(EXISTING_CHAPTER_UID),
                "chapterSlug": "existing-chapter",
                "chapterRevision": chapter_revision,
                "profileRevision": profile_revision,
            }
        ],
    }
    definition = {
        "chapterRevision": chapter_revision,
        "chapterId": "existing-chapter",
        "display": {
            "title": "Existing revised chapter"
            if change_type in {ChangeType.CHAPTER_REVISION, ChangeType.QUEST_REVISION}
            else "Existing chapter",
            "goalSummary": "Existing goal",
            "kernelReady": True,
        },
        "scene": {"chapterAssetRevision": "existing-asset-r1", "activityRevision": None},
        "runtime": {"entryStage": "STRANGER", "turnLimit": 30},
        "splitPromptBundleRevision": "existing-bundle-r1",
    }
    documents = tuple(
        sorted(
            (
                _document("QUEST", "main", quest),
                _document("PERSONA", "character", {"revision": persona_revision}),
                _document("CHAPTER_DEFINITION", str(EXISTING_CHAPTER_UID), definition),
                _document(
                    "RELATIONSHIP_PROFILE",
                    str(EXISTING_CHAPTER_UID),
                    {"revision": profile_revision},
                ),
                _document(
                    "CHAPTER_ASSET",
                    f"{EXISTING_CHAPTER_UID}:default",
                    {"chapterAssetId": "existing-asset-r1"},
                ),
                _document(
                    "SPLIT_PROMPT_BUNDLE",
                    str(EXISTING_CHAPTER_UID),
                    {"splitPromptBundleRevision": "existing-bundle-r1"},
                ),
                _document(
                    "GENERATION_PROFILE",
                    str(EXISTING_CHAPTER_UID),
                    {
                        "promptFrame": {"promptFrameRevision": "existing-frame-r1"},
                        "promptRoles": {"dialogue": {"promptVersion": "dialogue-r1"}},
                        "modelConfigs": {"dialogue": {"configVersion": "existing-model-r1"}},
                    },
                ),
            ),
            key=lambda item: (item.key.document_type, item.key.document_key),
        )
    )
    scope = {
        ChangeType.CHARACTER_REVISION: ChangeScope(change_type, True, (), False),
        ChangeType.CHAPTER_REVISION: ChangeScope(
            change_type, False, (EXISTING_CHAPTER_UID,), False
        ),
        ChangeType.QUEST_REVISION: ChangeScope(change_type, False, (EXISTING_CHAPTER_UID,), True),
    }[change_type]
    return AuthoringRevision(
        id=f"revision-{change_type.value.lower()}",
        project_id="project-existing",
        revision_number=2,
        previous_revision_id="revision-existing-r1",
        change_type=change_type,
        target_key=(
            str(EXISTING_CHAPTER_UID)
            if change_type is ChangeType.CHAPTER_REVISION
            else "main"
            if change_type is ChangeType.QUEST_REVISION
            else None
        ),
        snapshot_digest=snapshot_digest(documents),
        validation_state="VALIDATED",
        validation_report=None,
        created_by="author",
        documents=documents,
        scope=scope,
    )


def _two_chapter_quest_revision() -> AuthoringRevision:
    bindings = [
        {
            "chapterUid": str(EXISTING_CHAPTER_UID),
            "chapterSlug": "existing-chapter",
            "chapterRevision": "existing-source-r2",
            "profileRevision": "existing-profile-r1",
        },
        {
            "chapterUid": str(SECOND_CHAPTER_UID),
            "chapterSlug": "second-chapter",
            "chapterRevision": "second-source-r1",
            "profileRevision": "second-profile-r1",
        },
    ]
    quest = {
        "questRevision": "existing-quest-r2",
        "characterUid": str(EXISTING_CHARACTER_UID),
        "characterSlug": "existing",
        "display": {"name": "Existing", "tagline": "existing tagline", "order": 10},
        "personaRevision": "existing-persona-r1",
        "chapters": bindings,
    }

    def chapter_documents(
        chapter_uid: uuid.UUID,
        source_revision: str,
        profile_revision: str,
        asset_revision: str,
        bundle_revision: str,
        title: str,
    ) -> tuple[RevisionDocument, ...]:
        definition = {
            "chapterRevision": source_revision,
            "chapterId": title.lower().replace(" ", "-"),
            "display": {"title": title, "goalSummary": "Existing goal", "kernelReady": True},
            "scene": {"chapterAssetRevision": asset_revision, "activityRevision": None},
            "runtime": {"entryStage": "STRANGER", "turnLimit": 30},
            "splitPromptBundleRevision": bundle_revision,
        }
        generation = {
            "promptFrame": {"promptFrameRevision": "existing-frame-r1"},
            "promptRoles": {"dialogue": {"promptVersion": "dialogue-r1"}},
            "modelConfigs": {"dialogue": {"configVersion": "existing-model-r1"}},
        }
        return (
            _document("CHAPTER_DEFINITION", str(chapter_uid), definition),
            _document("RELATIONSHIP_PROFILE", str(chapter_uid), {"revision": profile_revision}),
            _document(
                "CHAPTER_ASSET",
                f"{chapter_uid}:default",
                {"chapterAssetId": asset_revision},
            ),
            _document(
                "SPLIT_PROMPT_BUNDLE",
                str(chapter_uid),
                {"splitPromptBundleRevision": bundle_revision},
            ),
            _document("GENERATION_PROFILE", str(chapter_uid), generation),
        )

    documents = tuple(
        sorted(
            (
                _document("QUEST", "main", quest),
                _document("PERSONA", "character", {"revision": "existing-persona-r1"}),
                *chapter_documents(
                    EXISTING_CHAPTER_UID,
                    "existing-source-r2",
                    "existing-profile-r1",
                    "existing-asset-r1",
                    "existing-bundle-r1",
                    "Existing revised chapter",
                ),
                *chapter_documents(
                    SECOND_CHAPTER_UID,
                    "second-source-r1",
                    "second-profile-r1",
                    "second-asset-r1",
                    "second-bundle-r1",
                    "Second chapter",
                ),
            ),
            key=lambda item: (item.key.document_type, item.key.document_key),
        )
    )
    return AuthoringRevision(
        id="revision-quest-two-chapters",
        project_id="project-existing",
        revision_number=2,
        previous_revision_id="revision-existing-r1",
        change_type=ChangeType.QUEST_REVISION,
        target_key="main",
        snapshot_digest=snapshot_digest(documents),
        validation_state="VALIDATED",
        validation_report=None,
        created_by="author",
        documents=documents,
        scope=ChangeScope(
            ChangeType.QUEST_REVISION,
            False,
            (EXISTING_CHAPTER_UID, SECOND_CHAPTER_UID),
            True,
        ),
    )


def _two_chapter_nonsemantic_revision() -> AuthoringRevision:
    revision = _two_chapter_quest_revision()
    return replace(
        revision,
        id="revision-quest-two-chapters-nonsemantic",
        scope=ChangeScope(
            ChangeType.QUEST_REVISION,
            False,
            (EXISTING_CHAPTER_UID, SECOND_CHAPTER_UID),
            False,
        ),
    )


@pytest_asyncio.fixture
async def pg_engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(content_metadata.create_all)
        await connection.execute(sa.insert(characters).values(character_uid=EXISTING_CHARACTER_UID))
        await connection.execute(
            sa.insert(chapters).values(
                chapter_uid=EXISTING_CHAPTER_UID,
                character_uid=EXISTING_CHARACTER_UID,
            )
        )
        character_version_id = (
            await connection.execute(
                sa.insert(character_versions)
                .values(
                    character_uid=EXISTING_CHARACTER_UID,
                    revision="existing-character-r1",
                    slug="existing",
                    name="Existing",
                    tagline="existing tagline",
                    display_order=10,
                    persona={"revision": "existing-persona-r1"},
                    payload_hash=_digest(
                        {
                            "characterUid": str(EXISTING_CHARACTER_UID),
                            "characterSlug": "existing",
                            "name": "Existing",
                            "tagline": "existing tagline",
                            "displayOrder": 10,
                            "persona": {"revision": "existing-persona-r1"},
                        }
                    ),
                )
                .returning(character_versions.c.id)
            )
        ).scalar_one()
        chapter_version_id = (
            await connection.execute(
                sa.insert(chapter_versions)
                .values(
                    chapter_uid=EXISTING_CHAPTER_UID,
                    revision="existing-chapter-r1",
                    source_chapter_revision="existing-source-r1",
                    slug="existing-chapter",
                    number=1,
                    title="Existing chapter",
                    goal="Existing goal",
                    turn_limit=30,
                    entry_stage="STRANGER",
                    kernel_ready=True,
                    payload={"existing": True},
                    payload_hash=_digest(
                        {
                            "chapterUid": str(EXISTING_CHAPTER_UID),
                            "characterUid": str(EXISTING_CHARACTER_UID),
                            "sourceChapterRevision": "existing-source-r1",
                            "chapterSlug": "existing-chapter",
                            "number": 1,
                            "title": "Existing chapter",
                            "goal": "Existing goal",
                            "turnLimit": 30,
                            "entryStage": "STRANGER",
                            "kernelReady": True,
                            "payload": {"existing": True},
                        }
                    ),
                )
                .returning(chapter_versions.c.id)
            )
        ).scalar_one()
        generation_version_id = (
            await connection.execute(
                sa.insert(generation_profile_versions)
                .values(
                    revision="existing-generation-r1",
                    payload={"existing": True},
                    payload_hash=_digest({"existing": True}),
                )
                .returning(generation_profile_versions.c.id)
            )
        ).scalar_one()
        await connection.execute(
            sa.insert(content_releases).values(id=HEAD, manifest_hash="d" * 64)
        )
        await connection.execute(
            sa.insert(release_characters).values(
                release_id=HEAD,
                character_uid=EXISTING_CHARACTER_UID,
                character_version_id=character_version_id,
                display_order=10,
            )
        )
        await connection.execute(
            sa.insert(release_chapters).values(
                release_id=HEAD,
                character_uid=EXISTING_CHARACTER_UID,
                chapter_uid=EXISTING_CHAPTER_UID,
                chapter_version_id=chapter_version_id,
                generation_profile_version_id=generation_version_id,
                number=1,
            )
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=HEAD)
        )
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_initial_overlay_preserves_existing_complete_snapshot(pg_engine: AsyncEngine) -> None:
    publisher = OverlayPublisher(pg_engine)
    revision = _initial_revision()
    plan = await publisher.plan(revision, HEAD)
    result = await publisher.publish(
        revision,
        HEAD,
        "publisher",
        planned_manifest_hash=plan.manifest_hash,
    )

    async with pg_engine.connect() as connection:
        character_uids = set(
            (
                await connection.execute(
                    sa.select(release_characters.c.character_uid).where(
                        release_characters.c.release_id == result.release_id
                    )
                )
            ).scalars()
        )
        chapter_uids = set(
            (
                await connection.execute(
                    sa.select(release_chapters.c.chapter_uid).where(
                        release_chapters.c.release_id == result.release_id
                    )
                )
            ).scalars()
        )
    assert character_uids == {EXISTING_CHARACTER_UID, NEW_CHARACTER_UID}
    assert chapter_uids == {EXISTING_CHAPTER_UID, NEW_CHAPTER_UID}


async def test_stale_expected_head_rejects_without_advancing(pg_engine: AsyncEngine) -> None:
    publisher = OverlayPublisher(pg_engine)

    with pytest.raises(ContentReleaseHeadConflict) as exc_info:
        await publisher.publish(
            _initial_revision(),
            "release-99999999999999999999999999999999",
            "publisher",
            planned_manifest_hash="0" * 64,
        )

    assert exc_info.value.details == {
        "expectedReleaseId": "release-99999999999999999999999999999999",
        "currentReleaseId": HEAD,
    }
    assert await publisher.current_head() == HEAD


async def test_planned_manifest_mismatch_rolls_back_before_publication(
    pg_engine: AsyncEngine,
) -> None:
    publisher = OverlayPublisher(pg_engine)

    with pytest.raises(ContentVerifyFailed):
        await publisher.publish(
            _initial_revision(),
            HEAD,
            "publisher",
            planned_manifest_hash="0" * 64,
        )

    assert await publisher.current_head() == HEAD
    async with pg_engine.connect() as connection:
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(content_releases))
        ).scalar_one() == 1


async def _memberships(engine: AsyncEngine, release_id: str):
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
                    release_chapters.c.character_uid,
                    release_chapters.c.chapter_uid,
                    release_chapters.c.chapter_version_id,
                    release_chapters.c.generation_profile_version_id,
                    release_chapters.c.number,
                ).where(release_chapters.c.release_id == release_id)
            )
        ).all()
    return (
        {row.character_uid: tuple(row[1:]) for row in character_rows},
        {row.chapter_uid: tuple(row[2:]) for row in chapter_rows},
    )


async def _publication_storage_counts(engine: AsyncEngine) -> tuple[int, ...]:
    counts = []
    async with engine.connect() as connection:
        for table in (
            content_releases,
            character_versions,
            chapter_versions,
            generation_profile_versions,
            release_characters,
            release_chapters,
        ):
            counts.append(
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(table))
                ).scalar_one()
            )
    return tuple(counts)


async def _canonical_manifest_from_storage(engine: AsyncEngine, release_id: str) -> str:
    """Independent projection of the canonical chat-svc CompiledRelease contract."""

    async with engine.connect() as connection:
        character_rows = (
            await connection.execute(
                sa.select(
                    release_characters.c.character_uid,
                    character_versions.c.revision,
                    release_characters.c.display_order,
                    character_versions.c.payload_hash,
                )
                .join(
                    character_versions,
                    character_versions.c.id == release_characters.c.character_version_id,
                )
                .where(release_characters.c.release_id == release_id)
            )
        ).all()
        chapter_rows = (
            await connection.execute(
                sa.select(
                    release_chapters.c.character_uid,
                    release_chapters.c.chapter_uid,
                    release_chapters.c.locale,
                    chapter_versions.c.revision,
                    generation_profile_versions.c.revision.label("generation_revision"),
                    release_chapters.c.number,
                    release_chapters.c.locale,
                    chapter_versions.c.payload_hash,
                    generation_profile_versions.c.payload_hash.label("generation_payload_hash"),
                )
                .join(
                    chapter_versions,
                    chapter_versions.c.id == release_chapters.c.chapter_version_id,
                )
                .join(
                    generation_profile_versions,
                    generation_profile_versions.c.id
                    == release_chapters.c.generation_profile_version_id,
                )
                .where(release_chapters.c.release_id == release_id)
            )
        ).all()
    generations = {(row.generation_revision, row.generation_payload_hash) for row in chapter_rows}
    return _digest(
        {
            "aggregates": sorted(
                [
                    ["character", str(row.character_uid), row.revision, row.payload_hash]
                    for row in character_rows
                ]
                + [
                    ["chapter", str(row.chapter_uid), row.revision, row.payload_hash]
                    for row in chapter_rows
                ]
                + [
                    ["generation_profile", revision, revision, payload_hash]
                    for revision, payload_hash in generations
                ]
            ),
            "memberships": sorted(
                [
                    [
                        "character",
                        str(row.character_uid),
                        row.revision,
                        row.display_order,
                    ]
                    for row in character_rows
                ]
                + [
                    [
                        "chapter",
                        str(row.character_uid),
                        str(row.chapter_uid),
                        row.revision,
                        row.generation_revision,
                        row.number,
                        # chat-svc 챕터 목록 재료는 언어를 싣는다(CompiledReleaseChapter).
                        row.locale,
                    ]
                    for row in chapter_rows
                ]
            ),
        }
    )


async def _add_second_and_other_character_to_head(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            sa.insert(characters),
            [
                {"character_uid": OTHER_CHARACTER_UID},
            ],
        )
        await connection.execute(
            sa.insert(chapters),
            [
                {
                    "chapter_uid": SECOND_CHAPTER_UID,
                    "character_uid": EXISTING_CHARACTER_UID,
                },
                {"chapter_uid": OTHER_CHAPTER_UID, "character_uid": OTHER_CHARACTER_UID},
            ],
        )
        other_character_projection = {
            "characterUid": str(OTHER_CHARACTER_UID),
            "characterSlug": "other",
            "name": "Other",
            "tagline": "untouched",
            "displayOrder": 30,
            "persona": {"revision": "other-persona-r1"},
        }
        other_character_id = (
            await connection.execute(
                sa.insert(character_versions)
                .values(
                    character_uid=OTHER_CHARACTER_UID,
                    revision="other-character-r1",
                    slug="other",
                    name="Other",
                    tagline="untouched",
                    display_order=30,
                    persona={"revision": "other-persona-r1"},
                    payload_hash=_digest(other_character_projection),
                )
                .returning(character_versions.c.id)
            )
        ).scalar_one()
        generation_id = (
            await connection.execute(
                sa.insert(generation_profile_versions)
                .values(
                    revision="extra-generation-r1",
                    payload={"seed": "extra"},
                    payload_hash=_digest({"seed": "extra"}),
                )
                .returning(generation_profile_versions.c.id)
            )
        ).scalar_one()
        chapter_ids: dict[uuid.UUID, int] = {}
        for chapter_uid, character_uid, number, slug in (
            (SECOND_CHAPTER_UID, EXISTING_CHARACTER_UID, 2, "second-chapter"),
            (OTHER_CHAPTER_UID, OTHER_CHARACTER_UID, 1, "other-chapter"),
        ):
            payload = {"seed": slug}
            projection = {
                "chapterUid": str(chapter_uid),
                "characterUid": str(character_uid),
                "sourceChapterRevision": f"{slug}-source-r1",
                "chapterSlug": slug,
                "number": number,
                "title": slug,
                "goal": "seed goal",
                "turnLimit": 10,
                "entryStage": "STRANGER",
                "kernelReady": True,
                "payload": payload,
            }
            chapter_ids[chapter_uid] = (
                await connection.execute(
                    sa.insert(chapter_versions)
                    .values(
                        chapter_uid=chapter_uid,
                        revision=f"{slug}-aggregate-r1",
                        source_chapter_revision=f"{slug}-source-r1",
                        slug=slug,
                        number=number,
                        title=slug,
                        goal="seed goal",
                        turn_limit=10,
                        entry_stage="STRANGER",
                        kernel_ready=True,
                        payload=payload,
                        payload_hash=_digest(projection),
                    )
                    .returning(chapter_versions.c.id)
                )
            ).scalar_one()
        await connection.execute(
            sa.insert(release_characters).values(
                release_id=HEAD,
                character_uid=OTHER_CHARACTER_UID,
                character_version_id=other_character_id,
                display_order=30,
            )
        )
        await connection.execute(
            sa.insert(release_chapters),
            [
                {
                    "release_id": HEAD,
                    "character_uid": EXISTING_CHARACTER_UID,
                    "chapter_uid": SECOND_CHAPTER_UID,
                    "chapter_version_id": chapter_ids[SECOND_CHAPTER_UID],
                    "generation_profile_version_id": generation_id,
                    "number": 2,
                },
                {
                    "release_id": HEAD,
                    "character_uid": OTHER_CHARACTER_UID,
                    "chapter_uid": OTHER_CHAPTER_UID,
                    "chapter_version_id": chapter_ids[OTHER_CHAPTER_UID],
                    "generation_profile_version_id": generation_id,
                    "number": 1,
                },
            ],
        )


async def test_quest_overlay_recompiles_all_character_chapters_and_matches_planned_manifest(
    pg_engine: AsyncEngine,
) -> None:
    await _add_second_and_other_character_to_head(pg_engine)
    publisher = OverlayPublisher(pg_engine)
    revision = _two_chapter_quest_revision()
    before_characters, before_chapters = await _memberships(pg_engine, HEAD)

    plan = await publisher.plan(revision, HEAD)
    result = await publisher.publish(
        revision,
        HEAD,
        "publisher",
        planned_manifest_hash=plan.manifest_hash,
    )
    after_characters, after_chapters = await _memberships(pg_engine, result.release_id)
    verification = await publisher.verify(result.release_id, plan.manifest_hash)

    first_revision = _digest(
        {
            "sources": sorted(
                [
                    ["quest", "existing-quest-r2"],
                    ["relationship_profile", "existing-profile-r1"],
                    ["chapter_definition", "existing-source-r2"],
                    ["chapter_asset", "existing-asset-r1"],
                    ["split_prompt_bundle", "existing-bundle-r1"],
                ]
            )
        }
    )
    second_revision = _digest(
        {
            "sources": sorted(
                [
                    ["quest", "existing-quest-r2"],
                    ["relationship_profile", "second-profile-r1"],
                    ["chapter_definition", "second-source-r1"],
                    ["chapter_asset", "second-asset-r1"],
                    ["split_prompt_bundle", "second-bundle-r1"],
                ]
            )
        }
    )
    async with pg_engine.connect() as connection:
        character_revision = (
            await connection.execute(
                sa.select(character_versions.c.revision)
                .join(
                    release_characters,
                    release_characters.c.character_version_id == character_versions.c.id,
                )
                .where(
                    release_characters.c.release_id == result.release_id,
                    release_characters.c.character_uid == EXISTING_CHARACTER_UID,
                )
            )
        ).scalar_one()
        revisions = {
            row.chapter_uid: row.revision
            for row in (
                await connection.execute(
                    sa.select(chapter_versions.c.chapter_uid, chapter_versions.c.revision)
                    .join(
                        release_chapters,
                        release_chapters.c.chapter_version_id == chapter_versions.c.id,
                    )
                    .where(
                        release_chapters.c.release_id == result.release_id,
                        release_chapters.c.character_uid == EXISTING_CHARACTER_UID,
                    )
                )
            )
        }

    assert revisions == {
        EXISTING_CHAPTER_UID: first_revision,
        SECOND_CHAPTER_UID: second_revision,
    }
    assert character_revision == _digest(
        {
            "sources": sorted(
                [
                    ["quest", "existing-quest-r2"],
                    ["persona", "existing-persona-r1"],
                ]
            )
        }
    )
    assert after_characters[EXISTING_CHARACTER_UID] != before_characters[EXISTING_CHARACTER_UID]
    assert after_chapters[EXISTING_CHAPTER_UID] != before_chapters[EXISTING_CHAPTER_UID]
    assert after_chapters[SECOND_CHAPTER_UID] != before_chapters[SECOND_CHAPTER_UID]
    assert after_characters[OTHER_CHARACTER_UID] == before_characters[OTHER_CHARACTER_UID]
    assert after_chapters[OTHER_CHAPTER_UID] == before_chapters[OTHER_CHAPTER_UID]
    assert result.manifest_hash == plan.manifest_hash == verification.actual_manifest_hash
    assert result.manifest_hash == await _canonical_manifest_from_storage(
        pg_engine, result.release_id
    )
    assert verification.passed


async def test_quest_preflight_requires_all_chapters_for_semantic_quest_change(
    pg_engine: AsyncEngine,
) -> None:
    revision = _two_chapter_quest_revision()
    incomplete_scope = replace(
        revision,
        scope=ChangeScope(
            ChangeType.QUEST_REVISION,
            False,
            (EXISTING_CHAPTER_UID,),
            True,
        ),
    )

    with pytest.raises(CharacterPackInvalid):
        await OverlayPublisher(pg_engine).plan(incomplete_scope, HEAD)


async def test_quest_preflight_rejects_single_chapter_nonsemantic_scope(
    pg_engine: AsyncEngine,
) -> None:
    chapter = _existing_revision(ChangeType.CHAPTER_REVISION)
    forged_quest = replace(
        chapter,
        change_type=ChangeType.QUEST_REVISION,
        target_key="main",
        scope=ChangeScope(
            ChangeType.QUEST_REVISION,
            False,
            (EXISTING_CHAPTER_UID,),
            False,
        ),
    )

    with pytest.raises(CharacterPackInvalid):
        await OverlayPublisher(pg_engine).plan(forged_quest, HEAD)


@pytest.mark.parametrize("operation", ("plan", "publish"))
async def test_nonsemantic_multi_chapter_overlay_rejects_missing_memberships_without_writes(
    pg_engine: AsyncEngine,
    operation: str,
) -> None:
    await _add_second_and_other_character_to_head(pg_engine)
    publisher = OverlayPublisher(pg_engine)
    revision = _two_chapter_nonsemantic_revision()
    accepted_plan = await publisher.plan(revision, HEAD)
    target_uids = (EXISTING_CHAPTER_UID, SECOND_CHAPTER_UID)
    async with pg_engine.begin() as connection:
        await connection.execute(
            sa.delete(release_chapters).where(
                release_chapters.c.release_id == HEAD,
                release_chapters.c.chapter_uid.in_(target_uids),
            )
        )
    before_memberships = await _memberships(pg_engine, HEAD)
    before_counts = await _publication_storage_counts(pg_engine)

    with pytest.raises(ContentVerifyFailed):
        if operation == "plan":
            await publisher.plan(revision, HEAD)
        else:
            await publisher.publish(
                revision,
                HEAD,
                "publisher",
                planned_manifest_hash=accepted_plan.manifest_hash,
            )

    assert await publisher.current_head() == HEAD
    assert await _memberships(pg_engine, HEAD) == before_memberships
    after_counts = await _publication_storage_counts(pg_engine)
    assert after_counts == before_counts


@pytest.mark.parametrize("change_type", list(ChangeType))
async def test_all_overlay_types_write_complete_snapshots_and_preserve_untouched_memberships(
    pg_engine: AsyncEngine,
    change_type: ChangeType,
) -> None:
    publisher = OverlayPublisher(pg_engine)
    before_characters, before_chapters = await _memberships(pg_engine, HEAD)
    revision = (
        _initial_revision()
        if change_type is ChangeType.INITIAL_CHARACTER
        else _existing_revision(change_type)
    )

    plan = await publisher.plan(revision, HEAD)
    result = await publisher.publish(
        revision,
        HEAD,
        "publisher",
        planned_manifest_hash=plan.manifest_hash,
    )
    after_characters, after_chapters = await _memberships(pg_engine, result.release_id)
    verification = await publisher.verify(result.release_id, result.manifest_hash)

    assert verification.passed
    assert verification.complete
    if change_type is ChangeType.INITIAL_CHARACTER:
        assert after_characters | before_characters == after_characters
        assert after_chapters | before_chapters == after_chapters
        assert after_characters[EXISTING_CHARACTER_UID] == before_characters[EXISTING_CHARACTER_UID]
        assert after_chapters[EXISTING_CHAPTER_UID] == before_chapters[EXISTING_CHAPTER_UID]
    elif change_type is ChangeType.CHARACTER_REVISION:
        assert after_characters[EXISTING_CHARACTER_UID] != before_characters[EXISTING_CHARACTER_UID]
        assert after_chapters == before_chapters
    elif change_type is ChangeType.CHAPTER_REVISION:
        assert after_characters == before_characters
        assert after_chapters[EXISTING_CHAPTER_UID] != before_chapters[EXISTING_CHAPTER_UID]
    else:
        assert after_characters[EXISTING_CHARACTER_UID] != before_characters[EXISTING_CHARACTER_UID]
        assert after_chapters[EXISTING_CHAPTER_UID] != before_chapters[EXISTING_CHAPTER_UID]


async def test_single_chapter_overlay_preserves_non_target_membership_in_variable_catalog(
    pg_engine: AsyncEngine,
) -> None:
    await _add_second_and_other_character_to_head(pg_engine)
    publisher = OverlayPublisher(pg_engine)
    before_characters, before_chapters = await _memberships(pg_engine, HEAD)
    revision = _existing_revision(ChangeType.CHAPTER_REVISION)

    plan = await publisher.plan(revision, HEAD)
    result = await publisher.publish(
        revision,
        HEAD,
        "publisher",
        planned_manifest_hash=plan.manifest_hash,
    )
    after_characters, after_chapters = await _memberships(pg_engine, result.release_id)
    verification = await publisher.verify(result.release_id, result.manifest_hash)

    assert verification.passed
    assert verification.complete
    assert after_characters == before_characters
    assert after_chapters[EXISTING_CHAPTER_UID] != before_chapters[EXISTING_CHAPTER_UID]
    assert after_chapters[SECOND_CHAPTER_UID] == before_chapters[SECOND_CHAPTER_UID]
    assert after_chapters[OTHER_CHAPTER_UID] == before_chapters[OTHER_CHAPTER_UID]


async def test_concurrent_writers_from_same_head_advance_exactly_once(
    pg_engine: AsyncEngine,
) -> None:
    publisher = OverlayPublisher(pg_engine)
    revision = _initial_revision()
    plan = await publisher.plan(revision, HEAD)
    results = await asyncio.gather(
        publisher.publish(
            revision,
            HEAD,
            "publisher-a",
            planned_manifest_hash=plan.manifest_hash,
        ),
        publisher.publish(
            revision,
            HEAD,
            "publisher-b",
            planned_manifest_hash=plan.manifest_hash,
        ),
        return_exceptions=True,
    )

    successes = [item for item in results if not isinstance(item, BaseException)]
    conflicts = [item for item in results if isinstance(item, ContentReleaseHeadConflict)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    assert await publisher.current_head() == successes[0].release_id
    async with pg_engine.connect() as connection:
        release_count = (
            await connection.execute(sa.select(sa.func.count()).select_from(content_releases))
        ).scalar_one()
    assert release_count == 2


async def test_immutable_key_with_different_payload_rolls_back_every_content_write(
    pg_engine: AsyncEngine,
) -> None:
    publisher = OverlayPublisher(pg_engine)
    initial = _initial_revision()
    initial_plan = await publisher.plan(initial, HEAD)
    published = await publisher.publish(
        initial,
        HEAD,
        "publisher",
        planned_manifest_hash=initial_plan.manifest_hash,
    )
    mutated_documents = []
    for document in initial.documents:
        if document.key.document_type == "GENERATION_PROFILE":
            body = document.body | {"temperature": 0.42}
            mutated_documents.append(replace(document, body=body, body_sha256=_digest(body)))
        else:
            mutated_documents.append(document)
    conflicting = replace(
        initial,
        id="revision-conflicting-generation",
        revision_number=2,
        previous_revision_id=initial.id,
        change_type=ChangeType.CHAPTER_REVISION,
        target_key=str(NEW_CHAPTER_UID),
        snapshot_digest=snapshot_digest(tuple(mutated_documents)),
        documents=tuple(mutated_documents),
        scope=ChangeScope(ChangeType.CHAPTER_REVISION, False, (NEW_CHAPTER_UID,), False),
    )
    async with pg_engine.connect() as connection:
        counts_before = []
        for table in (
            content_releases,
            character_versions,
            chapter_versions,
            generation_profile_versions,
        ):
            counts_before.append(
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(table))
                ).scalar_one()
            )

    conflicting_plan = await publisher.plan(conflicting, published.release_id)
    with pytest.raises(ContentImmutableVersionConflict):
        await publisher.publish(
            conflicting,
            published.release_id,
            "publisher",
            planned_manifest_hash=conflicting_plan.manifest_hash,
        )

    assert await publisher.current_head() == published.release_id
    async with pg_engine.connect() as connection:
        counts_after = []
        for table in (
            content_releases,
            character_versions,
            chapter_versions,
            generation_profile_versions,
        ):
            counts_after.append(
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(table))
                ).scalar_one()
            )
    assert counts_after == counts_before


async def test_verify_recomputes_manifest_and_detects_generation_payload_tampering(
    pg_engine: AsyncEngine,
) -> None:
    publisher = OverlayPublisher(pg_engine)
    revision = _initial_revision()
    plan = await publisher.plan(revision, HEAD)
    published = await publisher.publish(
        revision,
        HEAD,
        "publisher",
        planned_manifest_hash=plan.manifest_hash,
    )
    verified = await publisher.verify(published.release_id, published.manifest_hash)
    assert verified.passed

    async with pg_engine.begin() as connection:
        generation_id = (
            await connection.execute(
                sa.select(release_chapters.c.generation_profile_version_id).where(
                    release_chapters.c.release_id == published.release_id,
                    release_chapters.c.chapter_uid == NEW_CHAPTER_UID,
                )
            )
        ).scalar_one()
        await connection.execute(
            sa.update(generation_profile_versions)
            .where(generation_profile_versions.c.id == generation_id)
            .values(payload={"tampered": True})
        )

    failed = await publisher.verify(published.release_id, published.manifest_hash)
    assert not failed.passed
    assert not failed.complete
    assert "IMMUTABLE_PAYLOAD_HASH_MISMATCH" in failed.findings
    assert "INCOMPLETE_FK_PROJECTION" in failed.findings


# ── 언어별 발행 목록 ──────────────────────────────────────────────────────────
# chat-svc migration 0025·0027 이후 release 목록의 키에는 언어가 있다. 백오피스 저작 프로젝트는
# 캐릭터 × 언어 하나를 소유하고, 발행기는 퀘스트 문서가 적은 언어의 목록만 갈아 끼운다.

_LOCALIZED_REVISIONS = (
    "new-quest-r1",
    "new-persona-r1",
    "new-chapter-r1",
    "new-profile-r1",
    "new-asset-r1",
    "new-bundle-r1",
)


def _localized(revision: AuthoringRevision, locale: str, *, suffix: str) -> AuthoringRevision:
    """같은 캐릭터의 다른 언어 팩. 원문마다 언어를 적고 revision 이름을 언어별로 바꾼다."""

    documents = []
    for item in revision.documents:
        text = json.dumps(item.body, ensure_ascii=False)
        for name in _LOCALIZED_REVISIONS:
            text = text.replace(f'"{name}"', f'"{name.replace("-r1", f"-{suffix}")}"')
        body = json.loads(text)
        if item.key.document_type != "GENERATION_PROFILE":
            body["locale"] = locale
        documents.append(_document(item.key.document_type, item.key.document_key, body))
    documents = tuple(sorted(documents, key=lambda d: (d.key.document_type, d.key.document_key)))
    return replace(
        revision,
        id=f"{revision.id}-{locale}",
        project_id=f"{revision.project_id}-{locale}",
        documents=documents,
        snapshot_digest=snapshot_digest(documents),
    )


async def _publish_locale(engine: AsyncEngine, revision: AuthoringRevision, head: str) -> str:
    publisher = OverlayPublisher(engine)
    plan = await publisher.plan(revision, head)
    result = await publisher.publish(
        revision, head, "publisher", planned_manifest_hash=plan.manifest_hash
    )
    assert result.manifest_hash == plan.manifest_hash
    assert result.manifest_hash == await _canonical_manifest_from_storage(engine, result.release_id)
    assert (await publisher.verify(result.release_id, plan.manifest_hash)).passed
    return result.release_id


async def _locale_memberships(engine: AsyncEngine, release_id: str):
    async with engine.connect() as connection:
        characters = (
            await connection.execute(
                sa.select(
                    release_characters.c.character_uid,
                    release_characters.c.locale,
                    release_characters.c.character_version_id,
                ).where(release_characters.c.release_id == release_id)
            )
        ).all()
        chapters = (
            await connection.execute(
                sa.select(
                    release_chapters.c.chapter_uid,
                    release_chapters.c.locale,
                    release_chapters.c.chapter_version_id,
                ).where(release_chapters.c.release_id == release_id)
            )
        ).all()
    return (
        {(row.character_uid, row.locale): row.character_version_id for row in characters},
        {(row.chapter_uid, row.locale): row.chapter_version_id for row in chapters},
    )


async def test_second_locale_pack_joins_the_release_beside_the_first(pg_engine: AsyncEngine):
    ko_release = await _publish_locale(pg_engine, _initial_revision(), HEAD)
    ja_release = await _publish_locale(
        pg_engine, _localized(_initial_revision(), "ja", suffix="ja-r1"), ko_release
    )

    ko_characters, ko_chapters = await _locale_memberships(pg_engine, ko_release)
    characters, chapters = await _locale_memberships(pg_engine, ja_release)
    assert {key for key in characters if key[0] == NEW_CHARACTER_UID} == {
        (NEW_CHARACTER_UID, "ko"),
        (NEW_CHARACTER_UID, "ja"),
    }
    assert {key for key in chapters if key[0] == NEW_CHAPTER_UID} == {
        (NEW_CHAPTER_UID, "ko"),
        (NEW_CHAPTER_UID, "ja"),
    }
    # 한국어 목록은 그대로 복사됐고, 일본어는 자기 버전을 가리킨다.
    assert characters[NEW_CHARACTER_UID, "ko"] == ko_characters[NEW_CHARACTER_UID, "ko"]
    assert chapters[NEW_CHAPTER_UID, "ko"] == ko_chapters[NEW_CHAPTER_UID, "ko"]
    assert characters[NEW_CHARACTER_UID, "ja"] != characters[NEW_CHARACTER_UID, "ko"]


async def test_the_same_locale_cannot_be_introduced_twice(pg_engine: AsyncEngine):
    ja = _localized(_initial_revision(), "ja", suffix="ja-r1")
    release = await _publish_locale(pg_engine, ja, HEAD)

    with pytest.raises(ContentImmutableVersionConflict):
        await OverlayPublisher(pg_engine).plan(
            _localized(_initial_revision(), "ja", suffix="ja-r2"), release
        )


async def test_quest_revision_replaces_only_its_own_locale(pg_engine: AsyncEngine):
    ko_release = await _publish_locale(pg_engine, _initial_revision(), HEAD)
    ja_initial = _localized(_initial_revision(), "ja", suffix="ja-r1")
    ja_release = await _publish_locale(pg_engine, ja_initial, ko_release)
    before_characters, before_chapters = await _locale_memberships(pg_engine, ja_release)

    revised = _localized(_initial_revision(), "ja", suffix="ja-r2")
    ja_quest = replace(
        revised,
        id="revision-new-ja-r2",
        project_id=ja_initial.project_id,
        revision_number=2,
        previous_revision_id=ja_initial.id,
        change_type=ChangeType.QUEST_REVISION,
        target_key="main",
        scope=ChangeScope(ChangeType.QUEST_REVISION, False, (NEW_CHAPTER_UID,), True),
    )
    after_release = await _publish_locale(pg_engine, ja_quest, ja_release)
    after_characters, after_chapters = await _locale_memberships(pg_engine, after_release)

    assert after_characters[NEW_CHARACTER_UID, "ko"] == before_characters[NEW_CHARACTER_UID, "ko"]
    assert after_chapters[NEW_CHAPTER_UID, "ko"] == before_chapters[NEW_CHAPTER_UID, "ko"]
    assert after_characters[NEW_CHARACTER_UID, "ja"] != before_characters[NEW_CHARACTER_UID, "ja"]
    assert after_chapters[NEW_CHAPTER_UID, "ja"] != before_chapters[NEW_CHAPTER_UID, "ja"]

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
    RevisionDocument,
    snapshot_digest,
)

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]

HEAD = "release-11111111111111111111111111111111"
EXISTING_CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
EXISTING_CHAPTER_UID = uuid.UUID("22222222-2222-4222-8222-222222222222")
NEW_CHARACTER_UID = uuid.UUID("33333333-3333-4333-8333-333333333333")
NEW_CHAPTER_UID = uuid.UUID("44444444-4444-4444-8444-444444444444")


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
    result = await OverlayPublisher(pg_engine).publish(_initial_revision(), HEAD, "publisher")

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
        )

    assert exc_info.value.details == {
        "expectedReleaseId": "release-99999999999999999999999999999999",
        "currentReleaseId": HEAD,
    }
    assert await publisher.current_head() == HEAD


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

    result = await publisher.publish(revision, HEAD, "publisher")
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
    else:
        assert after_characters == before_characters
        assert after_chapters[EXISTING_CHAPTER_UID] != before_chapters[EXISTING_CHAPTER_UID]


async def test_concurrent_writers_from_same_head_advance_exactly_once(
    pg_engine: AsyncEngine,
) -> None:
    publisher = OverlayPublisher(pg_engine)
    results = await asyncio.gather(
        publisher.publish(_initial_revision(), HEAD, "publisher-a"),
        publisher.publish(_initial_revision(), HEAD, "publisher-b"),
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
    published = await publisher.publish(initial, HEAD, "publisher")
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

    with pytest.raises(ContentImmutableVersionConflict):
        await publisher.publish(conflicting, published.release_id, "publisher")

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
    published = await publisher.publish(_initial_revision(), HEAD, "publisher")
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

from __future__ import annotations

import copy
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.publisher import ContentVerifyFailed, OverlayPublisher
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
from app.domain.authoring import (
    AuthoringDocument,
    AuthoringLedger,
    AuthoringProject,
    ChapterSlot,
    DocumentKey,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeType,
    RevisionDocument,
    build_revision,
)
from app.services.validation import canonical_digest, validate_snapshot
from tests.pg_safety import require_destructive_test_database
from tests.test_pack_validation import (
    CHAPTER_UIDS,
    CHARACTER_UID,
    document,
    generation_profile_body,
    ledger,
    revision_documents,
    split_bundle_body,
)

BASE_HEAD = "release-00000000000000000000000000000009"
UNTOUCHED_CHARACTER_UID = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
UNTOUCHED_CHAPTER_UID = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
SECOND_FREE_CHAT_UID = uuid.UUID("50bb5d14-7ed0-4e84-bc87-a80c39442a61")


@dataclass(frozen=True, slots=True)
class _Memberships:
    characters: dict[uuid.UUID, tuple[int, int]]
    chapters: dict[uuid.UUID, tuple[uuid.UUID, int, int, int]]


@dataclass(frozen=True, slots=True)
class RehearsalResult:
    verify_status: str
    release_id: str
    planned_manifest_hash: str
    published_manifest_hash: str
    complete: bool
    character_count: int
    chapter_count: int
    untouched_preserved: bool
    unaffected_scope_preserved: bool


def _rehash(item: RevisionDocument, body: dict) -> RevisionDocument:
    return RevisionDocument(item.key, body, canonical_digest(body))


def _validated(candidate: AuthoringRevision, current_ledger: AuthoringLedger) -> AuthoringRevision:
    report = validate_snapshot(candidate, current_ledger)
    return replace(
        candidate,
        validation_state="VALIDATED",
        validation_report=report.to_dict(),
    )


def _project(current_ledger: AuthoringLedger) -> AuthoringProject:
    return AuthoringProject(
        "project-1",
        current_ledger.platform_character_id,
        current_ledger.character_uid,
        "ACTIVE",
        1,
        None,
        "rehearsal-author",
        current_ledger,
    )


def _workspace_documents(
    documents: tuple[RevisionDocument, ...],
) -> tuple[AuthoringDocument, ...]:
    return tuple(
        AuthoringDocument("project-1", item.key, item.body, item.body_sha256)
        for item in documents
    )


def _created_revision(
    *,
    revision_id: str,
    documents: tuple[RevisionDocument, ...],
    current_ledger: AuthoringLedger,
    intent: ChangeType,
    target_key: str | None,
    previous: AuthoringRevision | None,
) -> AuthoringRevision:
    return build_revision(
        project=_project(current_ledger),
        documents=_workspace_documents(documents),
        previous_revision=previous,
        intent=intent,
        target_key=target_key,
        ledger=current_ledger,
        created_by="rehearsal-author",
        revision_number=1 if previous is None else previous.revision_number + 1,
        revision_id=revision_id,
    )


def _initial_revision() -> AuthoringRevision:
    current_ledger = ledger()
    candidate = _created_revision(
        revision_id="revision-1",
        documents=revision_documents(),
        current_ledger=current_ledger,
        intent=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        previous=None,
    )
    return _validated(candidate, current_ledger)


def _persona_only_revision(initial: AuthoringRevision) -> tuple[AuthoringRevision, AuthoringLedger]:
    documents: list[RevisionDocument] = []
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("PERSONA", "character"):
            body["revision"] = "persona-r2"
            body["canon"]["facts"].append("새 장편을 준비한다")
        elif item.key == DocumentKey("QUEST", "main"):
            body["personaRevision"] = "persona-r2"
        documents.append(_rehash(item, body))
    snapshot = tuple(documents)
    current_ledger = ledger()
    candidate = _created_revision(
        revision_id="revision-persona-r2",
        documents=snapshot,
        current_ledger=current_ledger,
        intent=ChangeType.CHARACTER_REVISION,
        target_key=None,
        previous=initial,
    )
    return _validated(candidate, current_ledger), current_ledger


def _chapter_only_revision(initial: AuthoringRevision) -> tuple[AuthoringRevision, AuthoringLedger]:
    target_uid = CHAPTER_UIDS[0]
    documents: list[RevisionDocument] = []
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["chapters"][0]["chapterRevision"] = "chapter-1-r2"
        elif item.key == DocumentKey("CHAPTER_DEFINITION", str(target_uid)):
            body["chapterRevision"] = "chapter-1-r2"
            body["display"]["title"] = "챕터 1 리허설 개정"
        documents.append(_rehash(item, body))
    snapshot = tuple(documents)
    current_ledger = ledger()
    candidate = _created_revision(
        revision_id="revision-chapter-1-r2",
        documents=snapshot,
        current_ledger=current_ledger,
        intent=ChangeType.CHAPTER_REVISION,
        target_key=str(target_uid),
        previous=initial,
    )
    return _validated(candidate, current_ledger), current_ledger


def _multi_chapter_generation_revision(
    initial: AuthoringRevision,
) -> tuple[AuthoringRevision, AuthoringLedger]:
    target_uids = frozenset(CHAPTER_UIDS[:2])
    target_keys = {str(value) for value in target_uids}
    documents: list[RevisionDocument] = []
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        raw_uid = item.key.document_key.partition(":")[0]
        if raw_uid not in target_keys:
            documents.append(_rehash(item, body))
            continue
        index = CHAPTER_UIDS.index(uuid.UUID(raw_uid)) + 1
        bundle_revision = f"bundle-{index}-r2"
        model_revision = f"model-dialogue-{index}-r2"
        if item.key.document_type == "CHAPTER_DEFINITION":
            body["splitPromptBundleRevision"] = bundle_revision
        elif item.key.document_type == "SPLIT_PROMPT_BUNDLE":
            body["splitPromptBundleRevision"] = bundle_revision
            body["dialogue"]["modelConfigRevision"] = model_revision
        elif item.key.document_type == "GENERATION_PROFILE":
            body["promptRoles"]["dialogue"]["modelConfigRevision"] = model_revision
            body["modelConfigs"]["dialogue"]["configVersion"] = model_revision
        documents.append(_rehash(item, body))
    current_ledger = ledger()
    candidate = _created_revision(
        revision_id="revision-multi-generation-r2",
        documents=tuple(documents),
        current_ledger=current_ledger,
        intent=ChangeType.QUEST_REVISION,
        target_key="main",
        previous=initial,
    )
    return _validated(candidate, current_ledger), current_ledger


def _free_chat_addition_revision(
    initial: AuthoringRevision,
) -> tuple[AuthoringRevision, AuthoringLedger]:
    documents: list[RevisionDocument] = []
    fourth_uid = CHAPTER_UIDS[3]
    fourth_profile: dict | None = None
    fourth_definition: dict | None = None
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["questRevision"] = "quest-r2-free-chat"
            body["chapters"].append(
                {
                    "chapterUid": str(SECOND_FREE_CHAT_UID),
                    "chapterRevision": "chapter-5-r1",
                    "profileRevision": "profile-5-r1",
                }
            )
        elif item.key == DocumentKey("RELATIONSHIP_PROFILE", str(fourth_uid)):
            fourth_profile = copy.deepcopy(body)
        elif item.key == DocumentKey("CHAPTER_DEFINITION", str(fourth_uid)):
            fourth_definition = copy.deepcopy(body)
        documents.append(_rehash(item, body))
    assert fourth_profile is not None
    assert fourth_definition is not None

    fourth_profile |= {
        "profileId": "profile-5",
        "revision": "profile-5-r1",
        "chapterId": "chapter-5",
    }
    fourth_definition |= {
        "chapterRevision": "chapter-5-r1",
        "chapterId": "chapter-5",
        "display": fourth_definition["display"] | {"title": "두 번째 자유 대화"},
        "scene": fourth_definition["scene"]
        | {
            "sceneKey": "scene-5",
            "chapterAssetRevision": "asset-5-cafe",
            "backgrounds": {
                "CAFE": "asset-5-cafe",
                "PARK": "asset-5-park",
            },
        },
        "splitPromptBundleRevision": "bundle-5-r1",
    }
    bundle = split_bundle_body(5, free_chat=True)
    documents.extend(
        (
            document(
                "CHAPTER_DEFINITION",
                str(SECOND_FREE_CHAT_UID),
                fourth_definition,
            ),
            document(
                "RELATIONSHIP_PROFILE",
                str(SECOND_FREE_CHAT_UID),
                fourth_profile,
            ),
            document("SPLIT_PROMPT_BUNDLE", str(SECOND_FREE_CHAT_UID), bundle),
            document(
                "GENERATION_PROFILE",
                str(SECOND_FREE_CHAT_UID),
                generation_profile_body(bundle),
            ),
            document(
                "CHAPTER_ASSET",
                f"{SECOND_FREE_CHAT_UID}:cafe",
                {
                    "chapterAssetId": "asset-5-cafe",
                    "chapterId": "chapter-5",
                    "sceneFacts": ["조용한 카페다"],
                    "relationshipCanon": ["두 사람은 대화 중이다"],
                    "activityCandidates": [],
                },
            ),
            document(
                "CHAPTER_ASSET",
                f"{SECOND_FREE_CHAT_UID}:park",
                {
                    "chapterAssetId": "asset-5-park",
                    "chapterId": "chapter-5",
                    "sceneFacts": ["한적한 공원이다"],
                    "relationshipCanon": ["두 사람은 산책 중이다"],
                    "activityCandidates": [],
                },
            ),
        )
    )
    snapshot = tuple(
        sorted(documents, key=lambda item: (item.key.document_type, item.key.document_key))
    )
    current_ledger = replace(
        ledger(),
        chapter_slots=(
            *ledger().chapter_slots,
            ChapterSlot(5, SECOND_FREE_CHAT_UID, "FREE_CHAT", "DATING", None, "free-two"),
        ),
    )
    candidate = _created_revision(
        revision_id="revision-free-chat-r2",
        documents=snapshot,
        current_ledger=current_ledger,
        intent=ChangeType.QUEST_REVISION,
        target_key="main",
        previous=initial,
    )
    return _validated(candidate, current_ledger), current_ledger


async def _memberships(engine: AsyncEngine, release_id: str) -> _Memberships:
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
    return _Memberships(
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


async def _seed_untouched_head(engine: AsyncEngine) -> None:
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


class ReleaseRehearsal:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.publisher = OverlayPublisher(engine)

    async def current_head(self) -> str | None:
        return await self.publisher.current_head()

    async def _advance(self, candidate: AuthoringRevision, expected_head: str):
        plan = await self.publisher.plan(candidate, expected_head)
        published = await self.publisher.publish(
            candidate,
            expected_head,
            "rehearsal-publisher",
            planned_manifest_hash=plan.manifest_hash,
        )
        verified = await self.publisher.verify(published.release_id, plan.manifest_hash)
        return plan, published, verified

    async def run(self, fixture_name: str) -> RehearsalResult:
        base = await _memberships(self.engine, BASE_HEAD)
        initial = _initial_revision()
        first_plan, first, first_verify = await self._advance(initial, BASE_HEAD)
        assert first_verify.passed
        assert first.manifest_hash == first_plan.manifest_hash

        before_change = await _memberships(self.engine, first.release_id)
        plan = first_plan
        published = first
        verified = first_verify
        unaffected_scope_preserved = True
        if fixture_name == "persona_only":
            candidate, _current_ledger = _persona_only_revision(initial)
            plan, published, verified = await self._advance(candidate, first.release_id)
            after_change = await _memberships(self.engine, published.release_id)
            unaffected_scope_preserved = (
                after_change.chapters == before_change.chapters
                and after_change.characters[CHARACTER_UID]
                != before_change.characters[CHARACTER_UID]
            )
        elif fixture_name == "chapter_only":
            candidate, _current_ledger = _chapter_only_revision(initial)
            plan, published, verified = await self._advance(candidate, first.release_id)
            after_change = await _memberships(self.engine, published.release_id)
            unaffected_scope_preserved = (
                after_change.characters == before_change.characters
                and after_change.chapters[CHAPTER_UIDS[0]]
                != before_change.chapters[CHAPTER_UIDS[0]]
                and all(
                    after_change.chapters[chapter_uid] == before_change.chapters[chapter_uid]
                    for chapter_uid in CHAPTER_UIDS[1:]
                )
            )
        elif fixture_name == "multi_chapter_generation":
            candidate, _current_ledger = _multi_chapter_generation_revision(initial)
            plan, published, verified = await self._advance(candidate, first.release_id)
            after_change = await _memberships(self.engine, published.release_id)
            target_uids = frozenset(CHAPTER_UIDS[:2])
            unaffected_scope_preserved = (
                after_change.characters == before_change.characters
                and all(
                    after_change.chapters[chapter_uid][1]
                    != before_change.chapters[chapter_uid][1]
                    and after_change.chapters[chapter_uid][2]
                    != before_change.chapters[chapter_uid][2]
                    for chapter_uid in target_uids
                )
                and all(
                    after_change.chapters[chapter_uid] == before_change.chapters[chapter_uid]
                    for chapter_uid in CHAPTER_UIDS
                    if chapter_uid not in target_uids
                )
            )
        elif fixture_name == "free_chat_addition":
            candidate, _current_ledger = _free_chat_addition_revision(initial)
            plan, published, verified = await self._advance(candidate, first.release_id)
            after_change = await _memberships(self.engine, published.release_id)
            unaffected_scope_preserved = SECOND_FREE_CHAT_UID in after_change.chapters and {
                chapter_uid
                for chapter_uid, membership in after_change.chapters.items()
                if membership[0] == CHARACTER_UID
            } == {*CHAPTER_UIDS, SECOND_FREE_CHAT_UID}
        elif fixture_name != "initial_character":
            raise AssertionError(f"unknown rehearsal fixture: {fixture_name}")

        after = await _memberships(self.engine, published.release_id)
        untouched_preserved = (
            after.characters[UNTOUCHED_CHARACTER_UID] == base.characters[UNTOUCHED_CHARACTER_UID]
            and after.chapters[UNTOUCHED_CHAPTER_UID] == base.chapters[UNTOUCHED_CHAPTER_UID]
        )
        return RehearsalResult(
            verify_status="PASSED" if verified.passed else "FAILED",
            release_id=published.release_id,
            planned_manifest_hash=plan.manifest_hash,
            published_manifest_hash=published.manifest_hash,
            complete=verified.complete,
            character_count=len(after.characters),
            chapter_count=len(after.chapters),
            untouched_preserved=untouched_preserved,
            unaffected_scope_preserved=unaffected_scope_preserved,
        )


@pytest_asyncio.fixture
async def rehearsal() -> AsyncIterator[ReleaseRehearsal]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    await require_destructive_test_database(database_url, engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(content_metadata.create_all)
    await _seed_untouched_head(engine)
    try:
        yield ReleaseRehearsal(engine)
    finally:
        await engine.dispose()


@pytest.mark.pg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture_name",
    (
        "initial_character",
        "persona_only",
        "chapter_only",
        "multi_chapter_generation",
        "free_chat_addition",
    ),
)
async def test_release_rehearsal(fixture_name: str, rehearsal: ReleaseRehearsal) -> None:
    result = await rehearsal.run(fixture_name)

    assert result.verify_status == "PASSED"
    assert result.complete
    assert result.release_id == await rehearsal.current_head()
    assert result.planned_manifest_hash == result.published_manifest_hash
    assert result.character_count == 2
    assert result.chapter_count == (6 if fixture_name == "free_chat_addition" else 5)
    assert result.untouched_preserved
    assert result.unaffected_scope_preserved


@pytest.mark.pg
@pytest.mark.asyncio
async def test_real_multi_chapter_revision_rejects_missing_memberships_without_writes(
    rehearsal: ReleaseRehearsal,
) -> None:
    initial = _initial_revision()
    _first_plan, first, _first_verify = await rehearsal._advance(initial, BASE_HEAD)
    candidate, _current_ledger = _multi_chapter_generation_revision(initial)
    accepted_plan = await rehearsal.publisher.plan(candidate, first.release_id)
    target_uids = tuple(CHAPTER_UIDS[:2])
    async with rehearsal.engine.begin() as connection:
        await connection.execute(
            sa.delete(release_chapters).where(
                release_chapters.c.release_id == first.release_id,
                release_chapters.c.chapter_uid.in_(target_uids),
            )
        )
    before_memberships = await _memberships(rehearsal.engine, first.release_id)
    before_counts = await _publication_storage_counts(rehearsal.engine)

    with pytest.raises(ContentVerifyFailed):
        await rehearsal.publisher.publish(
            candidate,
            first.release_id,
            "rehearsal-publisher",
            planned_manifest_hash=accepted_plan.manifest_hash,
        )

    assert await rehearsal.current_head() == first.release_id
    assert await _memberships(rehearsal.engine, first.release_id) == before_memberships
    assert await _publication_storage_counts(rehearsal.engine) == before_counts

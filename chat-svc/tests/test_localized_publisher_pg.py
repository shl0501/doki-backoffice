from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.publisher import OverlayPublisher
from app.db.schema import (
    admin_metadata,
    content_metadata,
    content_release_head,
    content_releases,
    principals,
    release_chapters,
    release_characters,
    role_bindings,
)
from app.services.revisions import snapshot_digest
from app.services.validation import canonical_digest
from tests.pg_safety import require_destructive_test_database
from tests.test_localized_authoring import hindi_revision

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]
HEAD = "release-11111111111111111111111111111111"


@pytest_asyncio.fixture
async def locale_engine():
    url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(url)
    await require_destructive_test_database(url, engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.run_sync(admin_metadata.create_all)
        await connection.execute(
            sa.insert(principals),
            [
                {"actor_id": actor, "status": "ACTIVE"}
                for actor in ("author", "reviewer", "promoter", "owner")
            ],
        )
        await connection.execute(
            sa.insert(role_bindings),
            [
                {"id": "role-" + actor, "actor_id": actor, "role": role, "granted_by": "owner"}
                for actor, role in (
                    ("author", "AUTHOR"),
                    ("reviewer", "REVIEWER"),
                    ("promoter", "PROMOTER"),
                )
            ],
        )
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(content_metadata.create_all)
        await connection.execute(
            sa.insert(content_releases).values(id=HEAD, manifest_hash="a" * 64)
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=HEAD)
        )
    try:
        yield engine
    finally:
        await engine.dispose()


def localized_baseline(revision, locale):
    # DB 격리 회귀용 baseline이다. Hindi 원문 품질을 다른 언어로 평가하지 않는다.
    documents = []
    for item in revision.documents:
        body = json.loads(json.dumps(item.body, ensure_ascii=False).replace("-hi-", f"-{locale}-"))
        if item.key.document_type == "GENERATION_PROFILE":
            body["promptFrame"]["locale"] = locale
        else:
            body["locale"] = locale
        documents.append(replace(item, body=body, body_sha256=canonical_digest(body)))
    return replace(
        revision,
        id=f"revision-{locale}",
        documents=tuple(documents),
        snapshot_digest=snapshot_digest(tuple(documents)),
        validation_state="VALIDATED",
    )


async def publish(publisher, revision, head):
    plan = await publisher.plan(revision, head)
    result = await publisher.publish(
        revision, head, "promoter", planned_manifest_hash=plan.manifest_hash
    )
    verified = await publisher.verify(result.release_id, result.manifest_hash)
    assert verified.passed, verified.findings
    return result.release_id


async def memberships(engine, head):
    async with engine.connect() as connection:
        characters = (
            (
                await connection.execute(
                    sa.select(release_characters).where(release_characters.c.release_id == head)
                )
            )
            .mappings()
            .all()
        )
        chapters = (
            (
                await connection.execute(
                    sa.select(release_chapters).where(release_chapters.c.release_id == head)
                )
            )
            .mappings()
            .all()
        )
    return characters, chapters


async def test_hindi_publication_adds_a_locale_without_replacing_existing_membership(locale_engine):
    revision, _ = hindi_revision()
    publisher = OverlayPublisher(locale_engine)
    baseline_head = HEAD
    for locale in ("ko", "en", "ja"):
        baseline_head = await publish(
            publisher, localized_baseline(revision, locale), baseline_head
        )
    before = await memberships(locale_engine, baseline_head)
    hindi_head = await publish(
        publisher, replace(revision, validation_state="VALIDATED"), baseline_head
    )
    characters, chapters = await memberships(locale_engine, hindi_head)
    assert {row["locale"] for row in characters} == {"ko", "en", "ja", "hi"}
    assert {row["locale"] for row in chapters} == {"ko", "en", "ja", "hi"}
    assert [
        (r["character_uid"], r["character_version_id"]) for r in characters if r["locale"] != "hi"
    ] == [(r["character_uid"], r["character_version_id"]) for r in before[0]]
    assert [
        (r["chapter_uid"], r["chapter_version_id"]) for r in chapters if r["locale"] != "hi"
    ] == [(r["chapter_uid"], r["chapter_version_id"]) for r in before[1]]


@pytest.mark.parametrize("slug", ("han-somin", "lee-haeun", "lee-seoyeon", "park-sera", "seo-jian"))
async def test_actual_hindi_authoring_review_and_promotion_preserves_other_languages(
    locale_engine, slug
):
    from app.api.auth import AdminPrincipal
    from app.db.promotion_repository import SqlPromotionRepository
    from app.db.repository import SqlAuthoringRepository
    from app.domain.admin import EvidenceInput
    from app.services.authoring import AuthoringService
    from app.services.promotions import PromotionCommand, PromotionService, PromotionState
    from app.services.reviews import ReviewService
    from app.services.revisions import ChangeType, RevisionService
    from app.services.validation import ValidationReport, ValidationService, required_evidence
    from scripts.import_git_authoring import ReadOnlyContentHeadReader
    from tests.test_evidence_gate import evidence

    hindi, ledger = hindi_revision(slug)
    publisher = OverlayPublisher(locale_engine)
    baseline_head = HEAD
    for locale in ("ko", "en", "ja"):
        baseline_head = await publish(publisher, localized_baseline(hindi, locale), baseline_head)
    before = await memberships(locale_engine, baseline_head)

    class LedgerClient:
        async def get_authoring_ledger(self, platform_character_id):
            assert platform_character_id == ledger.platform_character_id
            return ledger

    author = AdminPrincipal("author", frozenset({"AUTHOR"}))
    reviewer = AdminPrincipal("reviewer", frozenset({"REVIEWER"}))
    promoter = AdminPrincipal("promoter", frozenset({"PROMOTER"}))
    repository = SqlAuthoringRepository(locale_engine)
    authoring = AuthoringService(repository, LedgerClient())
    revisions = RevisionService(repository, LedgerClient())
    project = await authoring.create_project(ledger.platform_character_id, author)
    ko = localized_baseline(hindi, "ko")
    await authoring.put_bundle(
        project.id, [(d.key, d.body) for d in ko.documents], 1, author
    )
    previous = await revisions.create_revision(
        project.id, ChangeType.INITIAL_CHARACTER, None, author
    )
    review = ReviewService(
        repository, ValidationService(repository, LedgerClient()), production=True
    )

    async def approve_revision(candidate):
        draft = (
            await review.create_draft(
                candidate.id,
                "힌디어 추가",
                author,
                request_id="create",
                idempotency_key=f"{candidate.id}:create",
            )
        ).draft
        draft = (
            await review.validate_draft(
                draft.id,
                draft.draft_version,
                author,
                request_id="validate",
                idempotency_key=f"{candidate.id}:validate",
            )
        ).draft
        report = ValidationReport.from_dict(draft.closure_report)
        requirements = sorted(
            required_evidence(candidate.scope, report),
            key=lambda r: (r.scenario, str(r.target_chapter_uid), r.identity),
        )
        for number, requirement in enumerate(requirements):
            sample = evidence(
                str(number),
                requirement.scenario,
                f"{candidate.id}:run-{number}",
                target=requirement.target_chapter_uid,
                background=requirement.identity
                if requirement.scenario == "FREE_CHAT_BACKGROUND"
                else None,
                validation_report=report,
            )
            content = {
                **sample.content,
                "characterUid": str(ledger.character_uid),
                "authoringRevisionId": candidate.id,
            }
            if requirement.scenario == "FULL_JOURNEY":
                # 두 독립 journey는 transcript 본문도 달라야 digest unique를 만족한다.
                content = json.loads(
                    json.dumps(content, ensure_ascii=False).replace("대화-", f"परीक्षण-{number}-")
                )
            command = EvidenceInput(
                sample.scenario,
                sample.target_chapter_uid,
                "deterministic-test",
                sample.run_id,
                sample.result,
                content,
                canonical_digest(content),
            )
            await review.add_evidence(
                draft.id,
                command,
                author,
                request_id=f"evidence-{number}",
                idempotency_key=f"{candidate.id}:evidence-{number}",
            )
        draft = await repository.get_draft(draft.id)
        draft = (
            await review.submit(
                draft.id,
                draft.draft_version,
                author,
                request_id="submit",
                idempotency_key=f"{candidate.id}:submit",
            )
        ).draft
        draft = (
            await review.approve(
                draft.id,
                draft.draft_version,
                reviewer,
                "독립 테스트 검토",
                request_id="approve",
                idempotency_key=f"{candidate.id}:approve",
            )
        ).draft
        return draft

    await approve_revision(previous)
    # 언어마다 저작 프로젝트를 따로 소유한다. 한국어 이력은 원래 프로젝트에 보존한다.
    hindi_project = await authoring.create_project(
        ledger.platform_character_id, author, locale="hi"
    )
    await authoring.put_bundle(
        hindi_project.id, [(d.key, d.body) for d in hindi.documents], 1, author
    )
    current = await revisions.create_revision(
        hindi_project.id, ChangeType.INITIAL_CHARACTER, None, author
    )
    assert current.scope.character_changed and current.scope.quest_changed
    assert (await repository.get_revision(previous.id)).documents == previous.documents
    draft = await approve_revision(current)
    service = PromotionService(
        SqlPromotionRepository(locale_engine), publisher, content_environment="staging"
    )
    command = PromotionCommand("staging", draft.id, draft.draft_version, baseline_head)
    promoted = await service.promote(command, promoter, "promote")
    assert promoted.state is PromotionState.PUBLISHED
    assert promoted.verify_status == "PASSED"
    assert (await service.promote(command, promoter, "promote")).id == promoted.id
    checked = await ReadOnlyContentHeadReader(locale_engine).verified_head()
    assert checked.release_id == promoted.target_release_id
    after = await memberships(locale_engine, checked.release_id)
    for original_rows, new_rows in zip(before, after, strict=True):
        assert sorted(
            (
                tuple(sorted((k, v) for k, v in row.items() if k != "release_id"))
                for row in original_rows
            ),
            key=str,
        ) == sorted(
            (
                tuple(sorted((k, v) for k, v in row.items() if k != "release_id"))
                for row in new_rows
                if row["locale"] != "hi"
            ),
            key=str,
        )
    assert {row["locale"] for row in after[0]} == {"ko", "en", "ja", "hi"}
    assert len([row for row in after[1] if row["locale"] == "hi"]) == 4


async def test_claimed_validated_mixed_locale_cannot_reach_publisher(locale_engine):
    from app.services.revisions import CharacterPackInvalid

    revision, _ = hindi_revision()
    documents = tuple(
        replace(
            d,
            body={**d.body, "locale": "en"},
            body_sha256=canonical_digest({**d.body, "locale": "en"}),
        )
        if d.key.document_type == "PERSONA"
        else d
        for d in revision.documents
    )
    candidate = replace(
        revision,
        documents=documents,
        snapshot_digest=snapshot_digest(documents),
        validation_state="VALIDATED",
    )
    publisher = OverlayPublisher(locale_engine)
    with pytest.raises(CharacterPackInvalid):
        await publisher.plan(candidate, HEAD)
    assert await publisher.current_head() == HEAD

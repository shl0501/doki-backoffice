from __future__ import annotations

import hashlib
import json
import os
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.db.promotion_repository import SqlPromotionRepository
from app.db.publisher import (
    ContentReleaseHeadConflict,
    OverlayPublisher,
    PublicationPlan,
    PublicationResult,
    VerificationResult,
)
from app.db.schema import (
    admin_metadata,
    audit_events,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
    content_metadata,
    content_release_head,
    content_releases,
    draft_evidence,
    draft_reviews,
    environment_promotions,
    idempotency_records,
    principals,
    role_bindings,
)
from app.domain.admin import DraftEvidence
from app.domain.authoring import DocumentKey
from app.services.promotions import (
    PromotionAttempt,
    PromotionCommand,
    PromotionRecord,
    PromotionService,
    PromotionState,
    VerifyStatus,
)
from app.services.reviews import active_evidence_digest
from app.services.revisions import ChangeScope, ChangeType, RevisionDocument, snapshot_digest

HEAD = "release-11111111111111111111111111111111"
TARGET = "release-22222222222222222222222222222222"
MANIFEST = "a" * 64
NOW = datetime(2026, 9, 5, tzinfo=UTC)
PROMOTER = AdminPrincipal("promoter", frozenset({"PROMOTER"}))
REVIEWER = "reviewer"
AUTHOR = "author"


def promotion(state: PromotionState = PromotionState.PENDING) -> PromotionRecord:
    return PromotionRecord(
        id="promotion-1",
        draft_id="draft-1",
        draft_version=3,
        environment="staging",
        state=state,
        actor_id="promoter",
        review_id="review-1",
        authoring_revision_id="revision-1",
        planned_manifest_hash=MANIFEST,
        artifact_sha256="b" * 64,
        closure_digest="c" * 64,
        expected_release_id=HEAD,
        source_environment=None,
        source_release_id=None,
        target_release_id=TARGET if state is PromotionState.PUBLISHED else None,
        verify_status=VerifyStatus.PASSED if state is PromotionState.PUBLISHED else None,
        error_code=None,
        created_at=NOW,
        completed_at=NOW if state is PromotionState.PUBLISHED else None,
    )


class FakeRepository:
    def __init__(self) -> None:
        self.pending = promotion()
        self.revision = SimpleNamespace(id="revision-1")
        self.claims = 0
        self.completed: list[tuple[str, str, str]] = []
        self.failures = []
        self.replay: PromotionRecord | None = None

    async def replay_promotion(self, **values):
        return self.replay

    async def resolve_promotion(self, **values):
        if self.replay is not None:
            return self.replay
        return self.revision

    async def claim_promotion(self, **values):
        self.claims += 1
        if self.replay is not None:
            return self.replay
        return PromotionAttempt(self.pending, self.revision, "idem-1")

    async def finalize_promotion(self, attempt, publication, verification, *, now):
        self.completed.append(
            (attempt.promotion.id, publication.release_id, verification.actual_manifest_hash)
        )
        return replace(
            attempt.promotion,
            state=(PromotionState.PUBLISHED if verification.passed else PromotionState.FAILED),
            target_release_id=publication.release_id,
            verify_status=(VerifyStatus.PASSED if verification.passed else VerifyStatus.FAILED),
            error_code=None if verification.passed else "CONTENT_VERIFY_FAILED",
            completed_at=now,
        )

    async def fail_promotion(self, attempt, error, *, now):
        self.failures.append((attempt.promotion.id, error.code))

    async def get_promotion(self, promotion_id):
        return self.pending if promotion_id == self.pending.id else None

    async def prepare_reconciliation(self, promotion_id, actor):
        if promotion_id != self.pending.id:
            return None
        if self.pending.state is not PromotionState.PENDING:
            return self.pending
        return PromotionAttempt(self.pending, self.revision, "idem-1")


class FakePublisher:
    def __init__(self) -> None:
        self.published = []
        self.verified = []

    async def plan(self, revision, expected_release_id):
        return PublicationPlan(expected_release_id, MANIFEST)

    async def publish(self, revision, expected_release_id, actor_id, *, planned_manifest_hash):
        self.published.append((revision, expected_release_id, actor_id, planned_manifest_hash))
        return PublicationResult(TARGET, MANIFEST)

    async def verify(self, release_id, expected_manifest_hash):
        self.verified.append((release_id, expected_manifest_hash))
        return VerificationResult(
            release_id,
            expected_manifest_hash,
            MANIFEST,
            MANIFEST,
            True,
            (),
        )

    async def current_head(self):
        return TARGET


def command() -> PromotionCommand:
    return PromotionCommand(
        environment="staging",
        draft_id="draft-1",
        draft_version=3,
        expected_release_id=HEAD,
    )


def production_command() -> PromotionCommand:
    return PromotionCommand(
        environment="production",
        draft_id="draft-1",
        draft_version=3,
        expected_release_id=HEAD,
        source_environment="staging",
        source_release_id=HEAD,
    )


@pytest.mark.asyncio
async def test_promote_separates_pending_content_and_finalization_transactions():
    repository = FakeRepository()
    publisher = FakePublisher()
    service = PromotionService(
        repository,
        publisher,
        content_environment="staging",
        clock=lambda: NOW,
        id_factory=lambda prefix: f"{prefix}-1",
    )
    result = await service.promote(command(), PROMOTER, "publish-1")

    assert result.state is PromotionState.PUBLISHED
    assert repository.claims == 1
    assert publisher.published == [(repository.revision, HEAD, "promoter", MANIFEST)]
    assert publisher.verified == [(TARGET, MANIFEST)]
    assert repository.completed == [("promotion-1", TARGET, MANIFEST)]


@pytest.mark.asyncio
async def test_completed_idempotency_replay_does_not_publish_again():
    repository = FakeRepository()
    repository.replay = promotion(PromotionState.PUBLISHED)
    publisher = FakePublisher()
    service = PromotionService(
        repository, publisher, content_environment="staging", clock=lambda: NOW
    )

    result = await service.promote(command(), PROMOTER, "publish-1")

    assert result.state is PromotionState.PUBLISHED
    assert publisher.published == []


@pytest.mark.asyncio
async def test_production_promotion_requires_dedicated_publisher_role_before_claim():
    repository = FakeRepository()
    publisher = FakePublisher()
    service = PromotionService(
        repository, publisher, content_environment="production", clock=lambda: NOW
    )

    with pytest.raises(AdminApiError) as exc_info:
        await service.promote(production_command(), PROMOTER, "publish-production-1")

    assert exc_info.value.code == "ADMIN_FORBIDDEN"
    assert repository.claims == 0
    assert publisher.published == []


@pytest.mark.asyncio
async def test_trusted_production_environment_rejects_staging_path_before_content_access():
    repository = FakeRepository()
    publisher = FakePublisher()
    service = PromotionService(
        repository, publisher, content_environment="production", clock=lambda: NOW
    )

    with pytest.raises(AdminApiError) as exc_info:
        await service.promote(command(), PROMOTER, "publish-bypass-1")

    assert exc_info.value.code == "PROMOTION_INTENT_CONFLICT"
    assert repository.claims == 0
    assert publisher.published == []


@pytest.mark.asyncio
async def test_verification_failure_finalizes_failed_promotion():
    repository = FakeRepository()
    publisher = FakePublisher()

    async def failed_verify(release_id, expected_manifest_hash):
        return VerificationResult(
            release_id,
            expected_manifest_hash,
            "d" * 64,
            MANIFEST,
            True,
            ("EXPECTED_MANIFEST_MISMATCH",),
        )

    publisher.verify = failed_verify
    service = PromotionService(
        repository, publisher, content_environment="staging", clock=lambda: NOW
    )

    result = await service.promote(command(), PROMOTER, "publish-1")

    assert result.state is PromotionState.FAILED
    assert result.verify_status is VerifyStatus.FAILED
    assert result.target_release_id == TARGET


@pytest.mark.asyncio
async def test_known_publication_conflict_is_terminalized_before_safe_error_rethrows():
    repository = FakeRepository()
    publisher = FakePublisher()

    async def conflict(_revision, expected_release_id, _actor_id, *, planned_manifest_hash=None):
        raise ContentReleaseHeadConflict(expected_release_id, TARGET)

    publisher.publish = conflict
    service = PromotionService(
        repository, publisher, content_environment="staging", clock=lambda: NOW
    )

    with pytest.raises(ContentReleaseHeadConflict):
        await service.promote(command(), PROMOTER, "publish-1")

    assert repository.failures == [("promotion-1", "CONTENT_RELEASE_HEAD_CONFLICT")]


@pytest.mark.asyncio
async def test_reconcile_surface_returns_terminal_record_without_publication():
    repository = FakeRepository()
    repository.pending = promotion(PromotionState.PUBLISHED)
    publisher = FakePublisher()
    service = PromotionService(
        repository, publisher, content_environment="staging", clock=lambda: NOW
    )

    result = await service.reconcile("promotion-1", PROMOTER)

    assert result.state is PromotionState.PUBLISHED
    assert publisher.published == []


def test_promotion_command_requires_expected_release_id_shape():
    with pytest.raises(ValueError):
        PromotionCommand(
            environment="staging",
            draft_id="draft-1",
            draft_version=3,
            expected_release_id="latest",
        )


def test_change_scope_contract_still_exposes_all_four_types():
    assert {ChangeScope(kind, False, (), False).kind for kind in ChangeType} == set(ChangeType)


def _json_digest(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@pytest_asyncio.fixture
async def admin_engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.run_sync(admin_metadata.create_all)
        for actor_id in (AUTHOR, REVIEWER, "promoter", "owner"):
            await connection.execute(
                sa.insert(principals).values(
                    actor_id=actor_id,
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        await connection.execute(
            sa.insert(role_bindings),
            [
                {
                    "id": "role-promoter",
                    "actor_id": "promoter",
                    "role": "PROMOTER",
                    "granted_by": "owner",
                    "granted_at": NOW,
                },
                {
                    "id": "role-reviewer",
                    "actor_id": REVIEWER,
                    "role": "REVIEWER",
                    "granted_by": "owner",
                    "granted_at": NOW,
                },
            ],
        )
        approved_character_uid = "66666666-6666-4666-8666-666666666666"
        approved_chapter_uid = "11111111-1111-4111-8111-111111111111"
        persona = {"revision": "persona-r1"}
        quest = {
            "questRevision": "quest-r1",
            "characterUid": approved_character_uid,
            "characterSlug": "approved-character",
            "display": {"name": "Approved", "tagline": "ready", "order": 1},
            "personaRevision": "persona-r1",
            "chapters": [
                {
                    "chapterUid": approved_chapter_uid,
                    "chapterSlug": "approved-chapter",
                    "chapterRevision": "chapter-r1",
                    "profileRevision": "profile-r1",
                }
            ],
        }
        definition = {
            "chapterRevision": "chapter-r1",
            "chapterId": "approved-chapter",
            "display": {
                "title": "Approved chapter",
                "goalSummary": "Ship safely",
                "kernelReady": True,
            },
            "scene": {"chapterAssetRevision": "asset-r1", "activityRevision": None},
            "runtime": {"entryStage": "STRANGER", "turnLimit": 30},
            "splitPromptBundleRevision": "bundle-r1",
        }
        generation = {
            "promptFrame": {"promptFrameRevision": "frame-r1"},
            "promptRoles": {"dialogue": {"promptVersion": "dialogue-r1"}},
            "modelConfigs": {"dialogue": {"configVersion": "model-r1"}},
        }
        documents = tuple(
            sorted(
                (
                    RevisionDocument(
                        DocumentKey("PERSONA", "character"), persona, _json_digest(persona)
                    ),
                    RevisionDocument(DocumentKey("QUEST", "main"), quest, _json_digest(quest)),
                    RevisionDocument(
                        DocumentKey("CHAPTER_DEFINITION", approved_chapter_uid),
                        definition,
                        _json_digest(definition),
                    ),
                    RevisionDocument(
                        DocumentKey("RELATIONSHIP_PROFILE", approved_chapter_uid),
                        {"revision": "profile-r1"},
                        _json_digest({"revision": "profile-r1"}),
                    ),
                    RevisionDocument(
                        DocumentKey("CHAPTER_ASSET", f"{approved_chapter_uid}:default"),
                        {"chapterAssetId": "asset-r1"},
                        _json_digest({"chapterAssetId": "asset-r1"}),
                    ),
                    RevisionDocument(
                        DocumentKey("SPLIT_PROMPT_BUNDLE", approved_chapter_uid),
                        {"splitPromptBundleRevision": "bundle-r1"},
                        _json_digest({"splitPromptBundleRevision": "bundle-r1"}),
                    ),
                    RevisionDocument(
                        DocumentKey("GENERATION_PROFILE", approved_chapter_uid),
                        generation,
                        _json_digest(generation),
                    ),
                ),
                key=lambda item: (item.key.document_type, item.key.document_key),
            )
        )
        report = {
            "schemaVersion": "authoring-validation-report-v1",
            "closureDigest": "c" * 64,
            "characterUid": "66666666-6666-4666-8666-666666666666",
            "progressionChapterUids": [
                "11111111-1111-4111-8111-111111111111",
                "22222222-2222-4222-8222-222222222222",
                "33333333-3333-4333-8333-333333333333",
            ],
            "freeChatChapterUids": ["44444444-4444-4444-8444-444444444444"],
            "freeChatBackgrounds": [
                {
                    "chapterUid": "44444444-4444-4444-8444-444444444444",
                    "backgrounds": ["CAFE"],
                }
            ],
            "findings": [],
        }
        await connection.execute(
            sa.insert(authoring_projects).values(
                id="project-1",
                platform_character_id=1,
                character_uid="66666666-6666-4666-8666-666666666666",
                state="ACTIVE",
                workspace_version=1,
                created_by=AUTHOR,
                updated_by=AUTHOR,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await connection.execute(
            sa.insert(authoring_revisions).values(
                id="revision-1",
                project_id="project-1",
                revision_number=1,
                previous_revision_id=None,
                change_type="INITIAL_CHARACTER",
                target_key=None,
                snapshot_digest=snapshot_digest(documents),
                validation_state="VALIDATED",
                validation_report=report,
                created_by=AUTHOR,
                created_at=NOW,
            )
        )
        await connection.execute(
            sa.insert(authoring_revision_documents),
            [
                {
                    "id": f"revision-document-{index}",
                    "revision_id": "revision-1",
                    "document_type": document.key.document_type,
                    "document_key": document.key.document_key,
                    "body": document.body,
                    "body_sha256": document.body_sha256,
                }
                for index, document in enumerate(documents, 1)
            ],
        )
        evidence_content = {
            "schemaVersion": "authoring-evidence-artifact-v1",
            "checks": [{"id": "check", "passed": True}],
        }
        evidence = DraftEvidence(
            id="evidence-1",
            draft_id="draft-1",
            authoring_revision_id="revision-1",
            scenario="FULL_JOURNEY",
            target_chapter_uid=None,
            model="model-1",
            run_id="run-1",
            result={"schemaVersion": "authoring-evidence-result-v1", "status": "PASS"},
            content=evidence_content,
            content_sha256=_json_digest(evidence_content),
            created_by=AUTHOR,
            created_at=NOW,
        )
        evidence_digest = active_evidence_digest((evidence,))
        await connection.execute(
            sa.insert(content_drafts).values(
                id="draft-1",
                state="APPROVED",
                draft_version=3,
                artifact_uri="s3://artifacts/draft-1",
                artifact_sha256="b" * 64,
                quest_revision="quest-r1",
                authoring_revision_id="revision-1",
                evidence_digest=evidence_digest,
                closure_digest="c" * 64,
                closure_report={"closureDigest": "c" * 64},
                created_by=AUTHOR,
                submitted_by=AUTHOR,
                created_at=NOW,
                updated_at=NOW,
                validated_at=NOW,
                submitted_at=NOW,
            )
        )
        await connection.execute(sa.insert(draft_evidence).values(evidence.to_record()))
        await connection.execute(
            sa.insert(draft_reviews).values(
                id="review-1",
                draft_id="draft-1",
                draft_version=3,
                decision="APPROVED",
                actor_id=REVIEWER,
                artifact_sha256="b" * 64,
                closure_digest="c" * 64,
                evidence_digest=evidence_digest,
                reason="approved",
                created_at=NOW,
            )
        )
    try:
        yield engine
    finally:
        await engine.dispose()


def _claim_values(*, key: str = "publish-1", request_hash: str = "f" * 64):
    return {
        "command": command(),
        "actor": PROMOTER,
        "idempotency_key": key,
        "request_hash": request_hash,
        "now": NOW,
        "promotion_id": f"promotion-{key}",
        "idempotency_id": f"idem-{key}",
        "audit_id": f"audit-{key}",
        "authoring_revision_id": "revision-1",
        "planned_manifest_hash": MANIFEST,
    }


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_claim_rechecks_current_approval_authorization_and_evidence_digest(
    admin_engine: AsyncEngine,
) -> None:
    repository = SqlPromotionRepository(admin_engine)

    attempt = await repository.claim_promotion(**_claim_values())

    assert isinstance(attempt, PromotionAttempt)
    assert attempt.promotion.state is PromotionState.PENDING
    assert attempt.revision.id == "revision-1"
    assert attempt.promotion.authoring_revision_id == "revision-1"
    assert attempt.promotion.planned_manifest_hash == MANIFEST
    async with admin_engine.connect() as connection:
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(environment_promotions))
        ).scalar_one() == 1
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(audit_events))
        ).scalar_one() == 1


@pytest.mark.pg
@pytest.mark.asyncio
async def test_pending_row_pins_revision_and_manifest_before_admin_finalization(
    admin_engine: AsyncEngine,
) -> None:
    async with admin_engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(content_metadata.create_all)
        await connection.execute(
            sa.insert(content_releases).values(id=HEAD, manifest_hash="d" * 64)
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=HEAD)
        )

    repository = SqlPromotionRepository(admin_engine)
    publisher = OverlayPublisher(admin_engine)
    candidate = await repository.resolve_promotion(
        command=command(),
        actor=PROMOTER,
        idempotency_key="publish-crash-boundary",
        request_hash="e" * 64,
    )
    assert not isinstance(candidate, PromotionRecord)
    plan = await publisher.plan(candidate, HEAD)
    attempt = await repository.claim_promotion(
        **(
            _claim_values(key="publish-crash-boundary", request_hash="e" * 64)
            | {
                "authoring_revision_id": candidate.id,
                "planned_manifest_hash": plan.manifest_hash,
            }
        )
    )
    assert isinstance(attempt, PromotionAttempt)

    async with admin_engine.connect() as connection:
        pending = (
            (
                await connection.execute(
                    sa.select(environment_promotions).where(
                        environment_promotions.c.id == attempt.promotion.id
                    )
                )
            )
            .mappings()
            .one()
        )
    assert pending["state"] == "PENDING"
    assert pending["authoring_revision_id"] == candidate.id
    assert pending["planned_manifest_hash"] == plan.manifest_hash

    publication = await publisher.publish(
        attempt.revision,
        HEAD,
        PROMOTER.actor_id,
        planned_manifest_hash=pending["planned_manifest_hash"],
    )

    async with admin_engine.connect() as connection:
        still_pending = (
            await connection.execute(
                sa.select(environment_promotions.c.state).where(
                    environment_promotions.c.id == attempt.promotion.id
                )
            )
        ).scalar_one()
        successor = (
            await connection.execute(
                sa.select(
                    content_releases.c.previous_release_id,
                    content_releases.c.manifest_hash,
                ).where(content_releases.c.id == publication.release_id)
            )
        ).one()
    assert still_pending == "PENDING"
    assert successor.previous_release_id == HEAD
    assert successor.manifest_hash == pending["planned_manifest_hash"]


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_claim_rejects_revoked_approver_before_pending(
    admin_engine: AsyncEngine,
) -> None:
    repository = SqlPromotionRepository(admin_engine)
    async with admin_engine.begin() as connection:
        await connection.execute(
            sa.update(role_bindings)
            .where(role_bindings.c.id == "role-reviewer")
            .values(revoked_by="owner", revoked_at=NOW)
        )

    with pytest.raises(Exception) as exc_info:
        await repository.claim_promotion(**_claim_values())

    assert getattr(exc_info.value, "code", None) == "APPROVED_FINGERPRINT_CONFLICT"
    async with admin_engine.connect() as connection:
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(environment_promotions))
        ).scalar_one() == 0


@pytest.mark.pg
@pytest.mark.asyncio
@pytest.mark.parametrize("invalidated", ["promoter-role", "evidence-digest"])
async def test_sql_claim_rechecks_authoritative_actor_and_active_evidence_before_pending(
    admin_engine: AsyncEngine,
    invalidated: str,
) -> None:
    repository = SqlPromotionRepository(admin_engine)
    async with admin_engine.begin() as connection:
        if invalidated == "promoter-role":
            await connection.execute(
                sa.update(role_bindings)
                .where(role_bindings.c.id == "role-promoter")
                .values(revoked_by="owner", revoked_at=NOW)
            )
        else:
            await connection.execute(
                sa.update(draft_evidence)
                .where(draft_evidence.c.id == "evidence-1")
                .values(content_sha256="9" * 64)
            )

    with pytest.raises(Exception) as exc_info:
        await repository.claim_promotion(**_claim_values())

    expected_code = (
        "ADMIN_FORBIDDEN" if invalidated == "promoter-role" else "APPROVED_FINGERPRINT_CONFLICT"
    )
    assert getattr(exc_info.value, "code", None) == expected_code
    async with admin_engine.connect() as connection:
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(environment_promotions))
        ).scalar_one() == 0
        assert (
            await connection.execute(sa.select(sa.func.count()).select_from(idempotency_records))
        ).scalar_one() == 0


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_terminal_idempotency_replays_and_reuse_conflicts(
    admin_engine: AsyncEngine,
) -> None:
    repository = SqlPromotionRepository(admin_engine)
    values = _claim_values()
    attempt = await repository.claim_promotion(**values)
    assert isinstance(attempt, PromotionAttempt)
    await repository.finalize_promotion(
        attempt,
        PublicationResult(TARGET, MANIFEST),
        VerificationResult(TARGET, MANIFEST, MANIFEST, MANIFEST, True, ()),
        now=NOW,
    )

    replay = await repository.claim_promotion(
        **(values | {"promotion_id": "promotion-unused", "idempotency_id": "idem-unused"})
    )
    assert isinstance(replay, PromotionRecord)
    assert replay.state is PromotionState.PUBLISHED
    assert replay.target_release_id == TARGET

    with pytest.raises(Exception) as exc_info:
        await repository.claim_promotion(
            **(
                values
                | {
                    "request_hash": "0" * 64,
                    "promotion_id": "promotion-conflict",
                    "idempotency_id": "idem-conflict",
                }
            )
        )
    assert getattr(exc_info.value, "code", None) == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_sql_terminal_conflict_replays_same_safe_error(admin_engine: AsyncEngine) -> None:
    repository = SqlPromotionRepository(admin_engine)
    values = _claim_values()
    attempt = await repository.claim_promotion(**values)
    assert isinstance(attempt, PromotionAttempt)
    conflict = ContentReleaseHeadConflict(HEAD, TARGET)
    await repository.fail_promotion(attempt, conflict, now=NOW)

    with pytest.raises(AdminApiError) as replayed:
        await repository.claim_promotion(
            **(values | {"promotion_id": "promotion-unused", "idempotency_id": "idem-unused"})
        )

    assert replayed.value.details == conflict.details
    stored = await repository.get_promotion(attempt.promotion.id)
    assert stored is not None
    assert stored.state is PromotionState.CONFLICT
    assert stored.error_code == "CONTENT_RELEASE_HEAD_CONFLICT"

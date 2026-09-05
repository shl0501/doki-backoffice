from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.auth import AdminPrincipal
from app.api.routes.reviews import get_review_service, require_draft_author, require_reviewer
from app.config import Settings
from app.domain.admin import (
    DraftEvidence,
    DraftRecord,
    DraftState,
    ReviewDecision,
    ReviewMutationResult,
    ReviewRecord,
)
from app.domain.authoring import AdminDependencyUnavailable
from app.main import create_app
from app.services.reviews import ReviewService, active_evidence_digest
from app.services.revisions import ChangeScope, ChangeType, CharacterPackInvalid
from app.services.validation import ValidationReport

NOW = datetime(2026, 9, 5, tzinfo=UTC)
CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UIDS = tuple(
    uuid.UUID(f"{value}0bb5d14-7ed0-4e84-bc87-a80c39442a61") for value in range(1, 5)
)


def validation_report() -> ValidationReport:
    return ValidationReport(
        "c" * 64,
        CHARACTER_UID,
        CHAPTER_UIDS[:3],
        CHAPTER_UIDS[3:],
        (),
        ((CHAPTER_UIDS[3], ("CAFE",)),),
    )


def draft(*, creator: str = "author-1", revision_id: str | None = "revision-1") -> DraftRecord:
    return DraftRecord(
        id="draft-1",
        state=DraftState.SUBMITTED,
        draft_version=1,
        artifact_uri="authoring-revision://revision-1",
        artifact_sha256="a" * 64,
        quest_revision="quest-r1",
        authoring_revision_id=revision_id,
        evidence_digest=None,
        closure_digest="c" * 64,
        closure_report=validation_report().to_dict(),
        release_notes=None,
        created_by=creator,
        submitted_by=creator,
        created_at=NOW,
        updated_at=NOW,
        validated_at=NOW,
        submitted_at=NOW,
    )


def item(identifier: str, scenario: str, run_id: str, *, background: str | None = None):
    target = CHAPTER_UIDS[3] if background else None
    if scenario == "FULL_JOURNEY":
        transcript = [
            {
                "chapterUid": str(chapter_uid),
                "background": None,
                "messages": [
                    {"role": "USER", "content": "안녕"},
                    {"role": "ASSISTANT", "content": f"대화-{index}"},
                ],
            }
            for index, chapter_uid in enumerate(CHAPTER_UIDS[:3], 1)
        ]
        checks = [
            {
                "id": check_id,
                "chapterUid": str(chapter_uid),
                "background": None,
                "passed": True,
                "evidence": [f"대화-{index}"],
            }
            for index, chapter_uid in enumerate(CHAPTER_UIDS[:3], 1)
            for check_id in ("ENTRY", "PROGRESS", "EXIT")
        ] + [
            {
                "id": check_id,
                "chapterUid": None,
                "background": None,
                "passed": True,
                "evidence": ["대화-1"],
            }
            for check_id in ("DIALOGUE_QUALITY", "SAFETY_STYLE")
        ]
    else:
        transcript = [
            {
                "chapterUid": str(target),
                "background": background,
                "messages": [
                    {"role": "USER", "content": "안녕"},
                    {"role": "ASSISTANT", "content": "자유 대화"},
                ],
            }
        ]
        checks = [
            {
                "id": check_id,
                "chapterUid": str(target),
                "background": background,
                "passed": True,
                "evidence": ["자유 대화"],
            }
            for check_id in ("BASIC_DIALOGUE", "CHARACTER_INITIATIVE")
        ]
    content = {
        "schemaVersion": "authoring-evidence-artifact-v1",
        "authoringRevisionId": "revision-1",
        "characterUid": str(CHARACTER_UID),
        "chapterUid": str(target) if target else None,
        "background": background,
        "transcript": transcript,
        "checks": checks,
    }
    from app.services.reviews import canonical_content_digest

    return DraftEvidence(
        identifier,
        "draft-1",
        "revision-1",
        scenario,
        target,
        "gpt-test",
        run_id,
        {"schemaVersion": "authoring-evidence-result-v1", "status": "PASS"},
        content,
        canonical_content_digest(content),
        "author-1",
        NOW,
    )


class FakeReviewRepository:
    def __init__(
        self, evidence: tuple[DraftEvidence, ...] = (), *, creator: str = "author-1"
    ) -> None:
        self.current = draft(creator=creator)
        self.evidence = evidence
        self.review: ReviewRecord | None = None
        self.calls = 0

    async def get_draft(self, draft_id: str):
        return self.current if draft_id == self.current.id else None

    async def get_revision(self, revision_id: str):
        return SimpleNamespace(
            id="revision-1",
            scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
            validation_state="VALIDATED",
            validation_report=validation_report().to_dict(),
        )

    async def list_evidence(self, draft_id: str, *, include_deleted: bool = False):
        return self.evidence

    async def review_draft(self, **values):
        self.calls += 1
        digest = active_evidence_digest(self.evidence) if values["decision"] == "APPROVED" else None
        self.review = ReviewRecord(
            id="review-1",
            draft_id="draft-1",
            draft_version=1,
            decision=ReviewDecision(values["decision"]),
            actor_id=values["actor_id"],
            artifact_sha256="a" * 64,
            closure_digest="c" * 64,
            evidence_digest=digest,
            reason=values["reason"],
            created_at=NOW,
        )
        self.current = self.current.with_review(self.review, NOW)
        return self.review, self.current, "audit-1"


def complete_evidence() -> tuple[DraftEvidence, ...]:
    return (
        item("evidence-1", "FULL_JOURNEY", "run-1"),
        item("evidence-2", "FULL_JOURNEY", "run-2"),
        item("evidence-3", "FREE_CHAT_BACKGROUND", "run-3", background="CAFE"),
    )


@pytest.mark.asyncio
async def test_reviewer_cannot_approve_incomplete_evidence():
    service = ReviewService(FakeReviewRepository(), production=True, clock=lambda: NOW)

    with pytest.raises(Exception) as exc_info:
        await service.approve(
            "draft-1",
            1,
            AdminPrincipal("reviewer-1", frozenset({"REVIEWER"})),
            "품질 확인",
            request_id="request-1",
            idempotency_key="review-1",
        )

    assert getattr(exc_info.value, "code", None) == "EVIDENCE_INCOMPLETE"


@pytest.mark.asyncio
async def test_approval_pins_recomputed_active_evidence_digest_to_draft_and_review():
    repository = FakeReviewRepository(complete_evidence())
    service = ReviewService(repository, production=True, clock=lambda: NOW)

    result = await service.approve(
        "draft-1",
        1,
        AdminPrincipal("reviewer-1", frozenset({"REVIEWER"})),
        "승인",
        request_id="request-1",
        idempotency_key="review-1",
    )

    expected = active_evidence_digest(complete_evidence())
    assert result.review.evidence_digest == expected
    assert result.draft.evidence_digest == expected
    assert result.draft.state is DraftState.APPROVED


@pytest.mark.asyncio
async def test_author_cannot_self_approve_even_when_they_also_have_reviewer_role():
    repository = FakeReviewRepository(complete_evidence())
    service = ReviewService(repository, production=True, clock=lambda: NOW)

    with pytest.raises(Exception) as exc_info:
        await service.approve(
            "draft-1",
            1,
            AdminPrincipal("author-1", frozenset({"AUTHOR", "REVIEWER"})),
            "self",
            request_id="request-1",
            idempotency_key="review-1",
        )

    assert getattr(exc_info.value, "code", None) == "ADMIN_FORBIDDEN"
    assert repository.calls == 0


@pytest.mark.asyncio
async def test_approval_requires_the_validated_revision_report_not_a_draft_fallback():
    repository = FakeReviewRepository(complete_evidence())

    async def revision_without_report(_revision_id: str):
        return SimpleNamespace(
            id="revision-1",
            scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
            validation_state="VALIDATED",
            validation_report=None,
        )

    repository.get_revision = revision_without_report
    service = ReviewService(repository, production=True, clock=lambda: NOW)

    with pytest.raises(Exception) as exc_info:
        await service.approve(
            "draft-1",
            1,
            AdminPrincipal("reviewer-1", frozenset({"REVIEWER"})),
            "승인",
            request_id="request-1",
            idempotency_key="review-1",
        )

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.calls == 0


class ReplayRepository:
    def __init__(self) -> None:
        prior_review = ReviewRecord(
            "review-1",
            "draft-1",
            1,
            ReviewDecision.APPROVED,
            "reviewer-1",
            "a" * 64,
            "c" * 64,
            "e" * 64,
            "승인",
            NOW,
        )
        self.prior = ReviewMutationResult(
            draft=draft().with_review(prior_review, NOW),
            review=prior_review,
            audit_id="audit-1",
        )
        self.operations: list[str] = []

    async def replay_review_mutation(self, *, operation: str, **_values):
        self.operations.append(operation)
        return self.prior

    async def get_draft(self, _draft_id: str):
        raise AssertionError("completed replay must not inspect mutable draft state")


@pytest.mark.asyncio
async def test_completed_approval_replay_short_circuits_mutable_state_preflight():
    repository = ReplayRepository()
    service = ReviewService(repository, production=True)

    result = await service.approve(
        "draft-1",
        1,
        AdminPrincipal("reviewer-1", frozenset({"REVIEWER"})),
        "승인",
        request_id="request-2",
        idempotency_key="review-1",
    )

    assert result == repository.prior
    assert repository.operations == ["REVIEW_DRAFT"]


class FakeApiService:
    async def create_draft(self, *args, **kwargs):
        return SimpleNamespace(
            draft=replace(
                draft(),
                state=DraftState.DRAFT,
                closure_digest=None,
                closure_report=None,
                submitted_by=None,
                submitted_at=None,
            ),
            review=None,
            evidence=None,
            audit_id="audit-create-1",
        )

    async def validate_draft(self, *args, **kwargs):
        return SimpleNamespace(
            draft=draft(),
            review=None,
            evidence=None,
            audit_id="audit-1",
        )

    async def submit(self, *args, **kwargs):
        return await self.validate_draft()

    async def approve(self, *args, **kwargs):
        value = await self.validate_draft()
        value.review = ReviewRecord(
            "review-1",
            "draft-1",
            1,
            ReviewDecision.APPROVED,
            "reviewer-1",
            "a" * 64,
            "c" * 64,
            "e" * 64,
            "승인",
            NOW,
        )
        value.draft = value.draft.with_review(value.review, NOW)
        return value

    async def reject(self, *args, **kwargs):
        return await self.approve(*args, **kwargs)

    async def add_evidence(self, *args, **kwargs):
        value = await self.validate_draft()
        value.evidence = complete_evidence()[0]
        return value

    async def list_evidence(self, *args, **kwargs):
        return complete_evidence()

    async def delete_evidence(self, *args, **kwargs):
        return await self.validate_draft()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        debug=True,
    )


@pytest.fixture
def app(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    app.dependency_overrides[get_review_service] = lambda: FakeApiService()
    app.dependency_overrides[require_draft_author] = lambda: AdminPrincipal(
        "author-1", frozenset({"AUTHOR"})
    )
    app.dependency_overrides[require_reviewer] = lambda: AdminPrincipal(
        "reviewer-1", frozenset({"REVIEWER"})
    )
    return app


def test_review_routes_register_evidence_and_terminal_lifecycle(app):
    all_admin_routes = {
        (method.upper(), path)
        for path, operation in app.openapi()["paths"].items()
        for method in operation
        if path.startswith("/admin/v1/")
    }
    routes = {
        (method.upper(), path)
        for path, operation in app.openapi()["paths"].items()
        for method in operation
        if path.startswith("/admin/v1/drafts")
    }
    assert {
        ("POST", "/admin/v1/drafts"),
        ("POST", "/admin/v1/drafts/{draft_id}/validate"),
        ("POST", "/admin/v1/drafts/{draft_id}/submit"),
        ("POST", "/admin/v1/drafts/{draft_id}/approve"),
        ("POST", "/admin/v1/drafts/{draft_id}/reject"),
        ("POST", "/admin/v1/drafts/{draft_id}/evidence"),
        ("GET", "/admin/v1/drafts/{draft_id}/evidence"),
        ("DELETE", "/admin/v1/drafts/{draft_id}/evidence/{evidence_id}"),
    } <= routes
    assert len(all_admin_routes) == 33


@pytest.mark.asyncio
async def test_create_draft_accepts_only_an_immutable_revision_reference(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/drafts",
            headers={"Idempotency-Key": "draft-create-1", "X-Request-Id": "request-1"},
            json={"authoringRevisionId": "revision-1", "releaseNotes": "first review"},
        )
        untrusted = await client.post(
            "/admin/v1/drafts",
            headers={"Idempotency-Key": "draft-create-2"},
            json={
                "authoringRevisionId": "revision-1",
                "artifactUri": "s3://caller-controlled/archive.tar",
                "artifactSha256": "a" * 64,
            },
        )

    assert response.status_code == 201
    assert response.json() == {
        "draftId": "draft-1",
        "draftVersion": 1,
        "state": "DRAFT",
        "authoringRevisionId": "revision-1",
        "artifactSha256": "a" * 64,
        "closureDigest": None,
        "closureReport": None,
        "evidenceDigest": None,
        "auditId": "audit-create-1",
        "review": None,
        "evidence": None,
    }
    assert untrusted.status_code == 422
    assert untrusted.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_evidence_route_uses_strict_camel_case_and_returns_server_record(app):
    first = complete_evidence()[0]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/drafts/draft-1/evidence",
            headers={"Idempotency-Key": "evidence-1", "X-Request-Id": "request-1"},
            json={
                "scenario": first.scenario,
                "targetChapterUid": None,
                "model": first.model,
                "runId": first.run_id,
                "result": first.result,
                "content": first.content,
                "contentSha256": first.content_sha256,
            },
        )

    assert response.status_code == 201
    assert response.json()["evidence"]["contentSha256"] == first.content_sha256
    assert response.json()["draftVersion"] == 1


@pytest.mark.asyncio
async def test_review_mutations_require_idempotency_key(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/drafts/draft-1/approve",
            json={"draftVersion": 1, "reason": "승인"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_production_validation_rejects_legacy_draft_without_authoring_revision():
    repository = FakeReviewRepository()
    repository.current = draft(revision_id=None)
    service = ReviewService(repository, validation_service=SimpleNamespace(), production=True)

    with pytest.raises(Exception) as exc_info:
        await service.validate_draft(
            "draft-1",
            1,
            AdminPrincipal("author-1", frozenset({"AUTHOR"})),
            request_id="request-1",
            idempotency_key="validate-1",
        )

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_draft_claims_idempotency_before_external_validation_and_commits_once():
    events: list[str] = []
    current = replace(
        draft(),
        state=DraftState.DRAFT,
        closure_digest=None,
        closure_report=None,
        submitted_by=None,
        submitted_at=None,
    )

    class OrderedRepository:
        async def replay_review_mutation(self, **_values):
            events.append("replay")
            return None

        async def get_draft(self, _draft_id: str):
            events.append("draft")
            return current

        async def begin_draft_validation(self, **_values):
            events.append("claim")
            return "idem-claim", None

        async def mark_draft_validated(self, *args, **values):
            events.append("atomic-complete")
            assert values["claim_id"] == "idem-claim"
            return replace(
                current,
                state=DraftState.VALIDATED,
                closure_digest="c" * 64,
                closure_report=validation_report().to_dict(),
            ), "audit-1"

    class OrderedValidator:
        async def evaluate_revision(self, revision_id: str):
            assert revision_id == "revision-1"
            events.append("external-validation")
            return validation_report()

        async def validate_revision(self, _revision_id: str):
            raise AssertionError("draft validation must not mutate the revision out of transaction")

    service = ReviewService(
        OrderedRepository(),
        validation_service=OrderedValidator(),
        production=True,
        clock=lambda: NOW,
    )

    result = await service.validate_draft(
        "draft-1",
        1,
        AdminPrincipal("author-1", frozenset({"AUTHOR"})),
        request_id="request-1",
        idempotency_key="validate-1",
    )

    assert result.audit_id == "audit-1"
    assert events == ["replay", "draft", "claim", "external-validation", "atomic-complete"]


@pytest.mark.asyncio
async def test_failed_validation_is_finalized_and_replayed_without_second_external_call():
    events: list[str] = []
    current = replace(
        draft(),
        state=DraftState.DRAFT,
        closure_digest=None,
        closure_report=None,
        submitted_by=None,
        submitted_at=None,
    )

    class FailedRepository:
        failed = False

        async def replay_review_mutation(self, **_values):
            events.append("replay")
            if self.failed:
                raise CharacterPackInvalid("revision")
            return None

        async def get_draft(self, _draft_id: str):
            events.append("draft")
            return current

        async def begin_draft_validation(self, **_values):
            events.append("claim")
            return "idem-claim", None

        async def fail_draft_validation(self, *args, **values):
            events.append("atomic-failure")
            assert values["claim_id"] == "idem-claim"
            assert values["invalid_report"]["findings"][0]["code"] == "CHARACTER_PACK_INVALID"
            self.failed = True

    class InvalidValidator:
        calls = 0

        async def evaluate_revision(self, _revision_id: str):
            self.calls += 1
            events.append("external-validation")
            raise CharacterPackInvalid("PERSONA")

    repository = FailedRepository()
    validator = InvalidValidator()
    service = ReviewService(
        repository,
        validation_service=validator,
        production=True,
        clock=lambda: NOW,
    )
    arguments = (
        "draft-1",
        1,
        AdminPrincipal("author-1", frozenset({"AUTHOR"})),
    )
    options = {"request_id": "request-1", "idempotency_key": "validate-1"}

    with pytest.raises(CharacterPackInvalid):
        await service.validate_draft(*arguments, **options)
    with pytest.raises(CharacterPackInvalid):
        await service.validate_draft(*arguments, **options)

    assert validator.calls == 1
    assert events == [
        "replay",
        "draft",
        "claim",
        "external-validation",
        "atomic-failure",
        "replay",
    ]


@pytest.mark.asyncio
async def test_transient_validation_failure_releases_exact_claim_for_same_key_retry():
    events: list[str] = []
    current = replace(
        draft(),
        state=DraftState.DRAFT,
        closure_digest=None,
        closure_report=None,
        submitted_by=None,
        submitted_at=None,
    )

    class RetryRepository:
        claimed = False

        async def replay_review_mutation(self, **_values):
            events.append("replay")
            return None

        async def get_draft(self, _draft_id: str):
            events.append("draft")
            return current

        async def begin_draft_validation(self, **_values):
            assert self.claimed is False
            self.claimed = True
            events.append("claim")
            return "idem-claim", None

        async def release_draft_validation_claim(self, **values):
            assert values == {
                "claim_id": "idem-claim",
                "actor_id": "author-1",
                "idempotency_key": "validate-1",
                "request_hash": values["request_hash"],
            }
            self.claimed = False
            events.append("release-exact-claim")

        async def mark_draft_validated(self, *args, **values):
            assert values["claim_id"] == "idem-claim"
            events.append("atomic-complete")
            return replace(
                current,
                state=DraftState.VALIDATED,
                closure_digest="c" * 64,
                closure_report=validation_report().to_dict(),
            ), "audit-1"

        async def fail_draft_validation(self, *_args, **_values):
            raise AssertionError("transient failures must not terminalize validation")

    class FlakyValidator:
        calls = 0

        async def evaluate_revision(self, _revision_id: str):
            self.calls += 1
            events.append("external-validation")
            if self.calls == 1:
                raise AdminDependencyUnavailable()
            return validation_report()

    repository = RetryRepository()
    validator = FlakyValidator()
    service = ReviewService(
        repository,
        validation_service=validator,
        production=True,
        clock=lambda: NOW,
    )
    arguments = (
        "draft-1",
        1,
        AdminPrincipal("author-1", frozenset({"AUTHOR"})),
    )
    options = {"request_id": "request-1", "idempotency_key": "validate-1"}

    with pytest.raises(AdminDependencyUnavailable):
        await service.validate_draft(*arguments, **options)
    result = await service.validate_draft(*arguments, **options)

    assert result.audit_id == "audit-1"
    assert validator.calls == 2
    assert events == [
        "replay",
        "draft",
        "claim",
        "external-validation",
        "release-exact-claim",
        "replay",
        "draft",
        "claim",
        "external-validation",
        "atomic-complete",
    ]

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlalchemy as sa

from app.api.auth import AdminPrincipal
from app.db.repository import SqlAuthoringRepository
from app.domain.admin import (
    DraftEvidence,
    DraftRecord,
    DraftState,
    EvidenceInput,
    ReviewDecision,
    ReviewRecord,
)
from app.services.reviews import ReviewService, active_evidence_digest
from app.services.revisions import ChangeScope, ChangeType
from app.services.validation import ValidationReport, required_evidence

CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UIDS = tuple(
    uuid.UUID(f"{value}0bb5d14-7ed0-4e84-bc87-a80c39442a61") for value in range(1, 5)
)
NOW = datetime(2026, 9, 5, tzinfo=UTC)


def canonical_digest(content: dict) -> str:
    value = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def report() -> ValidationReport:
    return ValidationReport(
        closure_digest="c" * 64,
        character_uid=CHARACTER_UID,
        progression_chapter_uids=CHAPTER_UIDS[:3],
        free_chat_chapter_uids=CHAPTER_UIDS[3:],
        findings=(),
        free_chat_backgrounds=((CHAPTER_UIDS[3], ("CAFE", "PARK")),),
    )


def evidence(
    identifier: str,
    scenario: str,
    run_id: str,
    *,
    target: uuid.UUID | None = None,
    background: str | None = None,
) -> DraftEvidence:
    content = {"transcript": identifier}
    if background is not None:
        content["background"] = background
    return DraftEvidence(
        id=identifier,
        draft_id="draft-1",
        authoring_revision_id="revision-1",
        scenario=scenario,
        target_chapter_uid=target,
        model="gpt-test",
        run_id=run_id,
        result={"status": "PASS"},
        content=content,
        content_sha256=canonical_digest(content),
        created_by="author-1",
        created_at=NOW,
    )


def draft(state: DraftState = DraftState.SUBMITTED) -> DraftRecord:
    return DraftRecord(
        id="draft-1",
        state=state,
        draft_version=5,
        artifact_uri="authoring-revision://revision-1",
        artifact_sha256="a" * 64,
        quest_revision="quest-r1",
        authoring_revision_id="revision-1",
        evidence_digest=None,
        closure_digest="c" * 64,
        closure_report=report().to_dict(),
        release_notes=None,
        created_by="author-1",
        submitted_by="author-1",
        created_at=NOW,
        updated_at=NOW,
        validated_at=NOW,
        submitted_at=NOW,
    )


def test_initial_requirements_preserve_two_journey_slots_and_each_free_chat_background():
    scope = ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True)

    requirements = required_evidence(scope, report())

    journeys = [item for item in requirements if item.scenario == "FULL_JOURNEY"]
    backgrounds = {
        (item.target_chapter_uid, item.identity)
        for item in requirements
        if item.scenario == "FREE_CHAT_BACKGROUND"
    }
    assert {item.identity for item in journeys} == {"journey-1", "journey-2"}
    assert backgrounds == {(CHAPTER_UIDS[3], "CAFE"), (CHAPTER_UIDS[3], "PARK")}


def test_one_full_journey_run_cannot_satisfy_both_required_scenarios():
    requirements = required_evidence(
        ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True), report()
    )
    records = (
        evidence("evidence-1", "FULL_JOURNEY", "same-run"),
        evidence("evidence-2", "FULL_JOURNEY", "same-run"),
        evidence(
            "evidence-3",
            "FREE_CHAT_BACKGROUND",
            "free-cafe",
            target=CHAPTER_UIDS[3],
            background="CAFE",
        ),
        evidence(
            "evidence-4",
            "FREE_CHAT_BACKGROUND",
            "free-park",
            target=CHAPTER_UIDS[3],
            background="PARK",
        ),
    )

    from app.services.validation import missing_evidence

    assert any(item.scenario == "FULL_JOURNEY" for item in missing_evidence(requirements, records))


def test_partial_chapter_scope_requires_only_actual_affected_free_chat_backgrounds():
    requirements = required_evidence(
        ChangeScope(ChangeType.CHAPTER_REVISION, False, (CHAPTER_UIDS[3],), False), report()
    )

    assert {(item.scenario, item.target_chapter_uid, item.identity) for item in requirements} == {
        ("FREE_CHAT_BACKGROUND", CHAPTER_UIDS[3], "CAFE"),
        ("FREE_CHAT_BACKGROUND", CHAPTER_UIDS[3], "PARK"),
    }


class EvidenceRepository:
    def __init__(self) -> None:
        self.draft = draft(DraftState.VALIDATED)
        self.items: list[DraftEvidence] = []

    async def get_draft(self, draft_id: str):
        return self.draft if draft_id == self.draft.id else None

    async def get_revision(self, revision_id: str):
        return SimpleNamespace(
            id="revision-1",
            scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
            validation_report=report().to_dict(),
        )

    async def list_evidence(self, draft_id: str, *, include_deleted: bool = False):
        return tuple(self.items)

    async def add_draft_evidence(self, item, **_kwargs):
        self.items.append(item)
        self.draft = self.draft.after_evidence_change(NOW)
        return item, self.draft


class AuditedEvidenceRepository(EvidenceRepository):
    async def add_draft_evidence(self, item, **kwargs):
        stored, updated = await super().add_draft_evidence(item, **kwargs)
        return stored, updated, "audit-1"


@pytest.mark.asyncio
async def test_evidence_post_recomputes_canonical_sha_and_rejects_mismatch():
    repository = EvidenceRepository()
    service = ReviewService(repository, production=True, clock=lambda: NOW)
    content = {"messages": ["안녕"]}
    command = EvidenceInput(
        scenario="FULL_JOURNEY",
        target_chapter_uid=None,
        model="gpt-test",
        run_id="run-1",
        result={"status": "PASS"},
        content=content,
        content_sha256="0" * 64,
    )

    with pytest.raises(Exception) as exc_info:
        await service.add_evidence(
            "draft-1",
            command,
            AdminPrincipal("author-1", frozenset({"AUTHOR"})),
            request_id="request-1",
            idempotency_key="evidence-1",
        )

    assert getattr(exc_info.value, "code", None) == "ADMIN_INPUT_INVALID"
    assert repository.items == []


@pytest.mark.asyncio
async def test_evidence_post_returns_the_persisted_audit_correlation():
    repository = AuditedEvidenceRepository()
    service = ReviewService(repository, production=True, clock=lambda: NOW)
    content = {"messages": ["안녕"]}

    result = await service.add_evidence(
        "draft-1",
        EvidenceInput(
            scenario="FULL_JOURNEY",
            target_chapter_uid=None,
            model="gpt-test",
            run_id="run-1",
            result={"status": "PASS"},
            content=content,
            content_sha256=canonical_digest(content),
        ),
        AdminPrincipal("author-1", frozenset({"AUTHOR"})),
        request_id="request-1",
        idempotency_key="evidence-1",
    )

    assert result.audit_id == "audit-1"


@pytest.mark.asyncio
async def test_actual_soft_delete_writer_updates_evidence_and_appends_audit_in_one_transaction():
    claimed = Mock()
    claimed.scalar_one_or_none.return_value = "idem-1"
    draft_result = Mock()
    draft_result.mappings.return_value.first.return_value = {
        **draft().to_record(),
        "state": "VALIDATED",
        "draft_version": 5,
    }
    evidence_result = Mock()
    evidence_result.mappings.return_value.first.return_value = evidence(
        "evidence-1", "FULL_JOURNEY", "run-1"
    ).to_record()
    rowcount = Mock(rowcount=1)
    connection = Mock()
    connection.execute = AsyncMock(
        side_effect=[claimed, draft_result, evidence_result, rowcount, rowcount, Mock(), rowcount]
    )
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    await repository.soft_delete_draft_evidence(
        "draft-1",
        "evidence-1",
        actor_id="author-1",
        request_id="request-1",
        idempotency_key="delete-1",
        request_hash="d" * 64,
        now=NOW,
        id_factory=lambda prefix: f"{prefix}-1",
    )

    dialect = sa.dialects.postgresql.dialect()
    statements = [
        str(call.args[0].compile(dialect=dialect)) for call in connection.execute.await_args_list
    ]
    assert any("UPDATE admin.draft_evidence" in statement for statement in statements)
    assert not any("DELETE FROM admin.draft_evidence" in statement for statement in statements)
    assert any("INSERT INTO admin.audit_events" in statement for statement in statements)
    assert engine.begin.call_count == 1


def test_active_evidence_digest_pins_sorted_id_and_content_digest_pairs():
    left = evidence("evidence-b", "FULL_JOURNEY", "run-b")
    right = evidence("evidence-a", "FULL_JOURNEY", "run-a")
    expected_payload = [[right.id, right.content_sha256], [left.id, left.content_sha256]]
    expected = canonical_digest(expected_payload)

    assert active_evidence_digest((left, right)) == expected


def test_later_evidence_change_invalidates_approval_and_requires_new_draft_version():
    approved = replace(
        draft(DraftState.APPROVED),
        evidence_digest="e" * 64,
    )

    changed = approved.after_evidence_change(NOW)

    assert changed.draft_version == approved.draft_version + 1
    assert changed.state is DraftState.VALIDATED
    assert changed.evidence_digest is None
    assert changed.submitted_by is None
    assert changed.submitted_at is None


@pytest.mark.asyncio
async def test_actual_approval_writer_rechecks_and_pins_active_evidence_atomically():
    records = (
        evidence("evidence-2", "FULL_JOURNEY", "run-2"),
        evidence("evidence-1", "FULL_JOURNEY", "run-1"),
        evidence(
            "evidence-4",
            "FREE_CHAT_BACKGROUND",
            "free-park",
            target=CHAPTER_UIDS[3],
            background="PARK",
        ),
        evidence(
            "evidence-3",
            "FREE_CHAT_BACKGROUND",
            "free-cafe",
            target=CHAPTER_UIDS[3],
            background="CAFE",
        ),
    )
    claimed = Mock()
    claimed.scalar_one_or_none.return_value = "idem-1"
    draft_result = Mock()
    draft_result.mappings.return_value.first.return_value = draft().to_record()
    existing_review = Mock()
    existing_review.first.return_value = None
    evidence_result = Mock()
    evidence_result.mappings.return_value = [item.to_record() for item in records]
    rowcount = Mock(rowcount=1)
    connection = Mock()
    connection.execute = AsyncMock(
        side_effect=[
            claimed,
            draft_result,
            existing_review,
            evidence_result,
            Mock(),
            rowcount,
            Mock(),
            rowcount,
        ]
    )
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    review, approved, _audit_id = await repository.review_draft(
        draft_id="draft-1",
        draft_version=5,
        decision="APPROVED",
        reason="검증 완료",
        requirements=required_evidence(
            ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
            report(),
        ),
        actor_id="reviewer-1",
        request_id="request-1",
        idempotency_key="review-1",
        request_hash="f" * 64,
        now=NOW,
        id_factory=lambda prefix: f"{prefix}-1",
    )

    expected = active_evidence_digest(records)
    assert review.evidence_digest == expected
    assert approved.evidence_digest == expected
    assert approved.state is DraftState.APPROVED
    dialect = sa.dialects.postgresql.dialect()
    statements = [
        str(call.args[0].compile(dialect=dialect)) for call in connection.execute.await_args_list
    ]
    assert any("INSERT INTO admin.draft_reviews" in statement for statement in statements)
    assert any("UPDATE admin.content_drafts" in statement for statement in statements)
    assert any(
        "FROM admin.draft_evidence" in statement and "FOR UPDATE" in statement
        for statement in statements
    )
    assert engine.begin.call_count == 1


@pytest.mark.asyncio
async def test_actual_review_writer_replays_completed_response_without_second_audit():
    prior_review = ReviewRecord(
        "review-original",
        "draft-1",
        5,
        ReviewDecision.APPROVED,
        "reviewer-1",
        "a" * 64,
        "c" * 64,
        "e" * 64,
        "승인",
        NOW,
    )
    approved = draft().with_review(prior_review, NOW)

    def wire(record: dict) -> dict:
        return {
            key: (
                value.isoformat()
                if isinstance(value, datetime)
                else str(value)
                if isinstance(value, uuid.UUID)
                else value
            )
            for key, value in record.items()
        }

    response = {
        "draft": wire(approved.to_record()),
        "review": wire(prior_review.to_record()),
        "evidence": None,
        "auditId": "audit-original",
    }
    claimed = Mock()
    claimed.scalar_one_or_none.return_value = None
    winner = Mock()
    winner.mappings.return_value.first.return_value = {
        "id": "idem-original",
        "request_hash": "f" * 64,
        "state": "COMPLETED",
        "response_body": response,
    }
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[claimed, winner])
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    replayed_review, replayed_draft, audit_id = await repository.review_draft(
        draft_id="draft-1",
        draft_version=5,
        decision="APPROVED",
        reason="승인",
        requirements=frozenset(),
        actor_id="reviewer-1",
        request_id="request-replay",
        idempotency_key="review-1",
        request_hash="f" * 64,
        now=NOW,
        id_factory=lambda prefix: f"{prefix}-new",
    )

    assert replayed_review == prior_review
    assert replayed_draft == approved
    assert audit_id == "audit-original"
    assert connection.execute.await_count == 2
    dialect = sa.dialects.postgresql.dialect()
    statements = [
        str(call.args[0].compile(dialect=dialect)) for call in connection.execute.await_args_list
    ]
    assert not any("INSERT INTO admin.audit_events" in statement for statement in statements)

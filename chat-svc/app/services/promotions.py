"""Promotion orchestration across separate Admin and Content transactions."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from app.api.auth import AdminPrincipal, require_roles
from app.api.errors import AdminApiError
from app.db.publisher import (
    ContentImmutableVersionConflict,
    ContentReleaseHeadConflict,
    ContentVerifyFailed,
    OverlayPublisher,
    PublicationPlan,
    PublicationResult,
    VerificationResult,
)
from app.domain.authoring import AdminDependencyUnavailable
from app.services.reviews import request_fingerprint
from app.services.revisions import AuthoringRevision

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")
_ENVIRONMENT = re.compile(r"[a-z][a-z0-9-]{0,63}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


class PromotionState(StrEnum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    CONFLICT = "CONFLICT"
    FAILED = "FAILED"


class VerifyStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"


class PromotionNotFound(AdminApiError):
    def __init__(self) -> None:
        super().__init__("PROMOTION_NOT_FOUND", "배포 기록을 찾을 수 없습니다.", False, {}, 404)


@dataclass(frozen=True, slots=True)
class PromotionCommand:
    environment: str
    draft_id: str
    draft_version: int
    expected_release_id: str
    source_environment: str | None = None
    source_release_id: str | None = None
    request_id: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.environment, str)
            or _ENVIRONMENT.fullmatch(self.environment) is None
        ):
            raise ValueError("invalid environment")
        if not isinstance(self.draft_id, str) or _IDENTIFIER.fullmatch(self.draft_id) is None:
            raise ValueError("invalid draft id")
        if type(self.draft_version) is not int or not 1 <= self.draft_version <= 2_147_483_647:
            raise ValueError("invalid draft version")
        if (
            not isinstance(self.expected_release_id, str)
            or _RELEASE_ID.fullmatch(self.expected_release_id) is None
        ):
            raise ValueError("invalid expected release id")
        if (self.source_environment is None) != (self.source_release_id is None):
            raise ValueError("incomplete source lineage")
        if self.environment == "production":
            if (
                self.source_environment is None
                or self.source_environment == "production"
                or not isinstance(self.source_environment, str)
                or _ENVIRONMENT.fullmatch(self.source_environment) is None
                or not isinstance(self.source_release_id, str)
                or _RELEASE_ID.fullmatch(self.source_release_id) is None
            ):
                raise ValueError("invalid production source lineage")
        elif self.source_environment is not None:
            raise ValueError("source lineage is production-only")
        if self.request_id is not None and (
            not isinstance(self.request_id, str) or _IDENTIFIER.fullmatch(self.request_id) is None
        ):
            raise ValueError("invalid request id")

    def fingerprint_payload(self) -> dict[str, object]:
        return {
            "environment": self.environment,
            "draftId": self.draft_id,
            "draftVersion": self.draft_version,
            "expectedReleaseId": self.expected_release_id,
            "sourceEnvironment": self.source_environment,
            "sourceReleaseId": self.source_release_id,
        }


@dataclass(frozen=True, slots=True)
class PromotionRecord:
    id: str
    draft_id: str
    draft_version: int
    environment: str
    state: PromotionState
    actor_id: str
    review_id: str
    authoring_revision_id: str | None
    planned_manifest_hash: str | None
    artifact_sha256: str
    closure_digest: str
    expected_release_id: str
    source_environment: str | None
    source_release_id: str | None
    target_release_id: str | None
    verify_status: VerifyStatus | None
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_record(cls, row) -> PromotionRecord:
        return cls(
            id=row["id"],
            draft_id=row["draft_id"],
            draft_version=row["draft_version"],
            environment=row["environment"],
            state=PromotionState(row["state"]),
            actor_id=row["actor_id"],
            review_id=row["review_id"],
            authoring_revision_id=row.get("authoring_revision_id"),
            planned_manifest_hash=row.get("planned_manifest_hash"),
            artifact_sha256=row["artifact_sha256"],
            closure_digest=row["closure_digest"],
            expected_release_id=row["expected_release_id"],
            source_environment=row.get("source_environment"),
            source_release_id=row.get("source_release_id"),
            target_release_id=row.get("target_release_id"),
            verify_status=(
                None if row.get("verify_status") is None else VerifyStatus(row["verify_status"])
            ),
            error_code=row.get("error_code"),
            created_at=row["created_at"],
            completed_at=row.get("completed_at"),
        )


@dataclass(frozen=True, slots=True)
class PromotionAttempt:
    promotion: PromotionRecord
    revision: AuthoringRevision
    idempotency_id: str
    executor_actor_id: str | None = None


class PromotionRepository(Protocol):
    async def replay_promotion(self, **values) -> PromotionRecord | None: ...

    async def resolve_promotion(self, **values) -> AuthoringRevision | PromotionRecord: ...

    async def claim_promotion(self, **values) -> PromotionAttempt | PromotionRecord: ...

    async def finalize_promotion(
        self,
        attempt: PromotionAttempt,
        publication: PublicationResult,
        verification: VerificationResult,
        *,
        now: datetime,
    ) -> PromotionRecord: ...

    async def fail_promotion(
        self,
        attempt: PromotionAttempt,
        error: AdminApiError,
        *,
        now: datetime,
    ) -> PromotionRecord: ...

    async def get_promotion(self, promotion_id: str) -> PromotionRecord | None: ...

    async def prepare_reconciliation(
        self, promotion_id: str, actor: AdminPrincipal
    ) -> PromotionAttempt | PromotionRecord: ...


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class PromotionService:
    def __init__(
        self,
        repository: PromotionRepository,
        publisher: OverlayPublisher,
        *,
        content_environment: str,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        if _ENVIRONMENT.fullmatch(content_environment) is None:
            raise ValueError("invalid content environment")
        self.content_environment = content_environment
        self.clock = clock
        self.id_factory = id_factory

    async def promote(
        self,
        command: PromotionCommand,
        actor: AdminPrincipal,
        idempotency_key: str,
    ) -> PromotionRecord:
        if command.environment != self.content_environment:
            raise _promotion_intent_conflict()
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key.strip()) <= 200:
            raise AdminApiError(
                "ADMIN_INPUT_INVALID", "입력값이 올바르지 않습니다.", False, {}, 422
            )
        key = idempotency_key.strip()
        request_hash = request_fingerprint(
            "PROMOTE_DRAFT",
            actor.actor_id,
            command.draft_id,
            command.fingerprint_payload(),
        )
        try:
            replay = await self.repository.replay_promotion(
                command=command,
                actor=actor,
                idempotency_key=key,
                request_hash=request_hash,
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if replay is not None:
            return replay
        required_role = (
            "PRODUCTION_PUBLISHER" if command.environment == "production" else "PROMOTER"
        )
        require_roles(actor, required_role)
        try:
            resolved = await self.repository.resolve_promotion(
                command=command,
                actor=actor,
                idempotency_key=key,
                request_hash=request_hash,
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if isinstance(resolved, PromotionRecord):
            return resolved
        revision = resolved
        try:
            plan: PublicationPlan = await self.publisher.plan(
                revision,
                command.expected_release_id,
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        try:
            claimed = await self.repository.claim_promotion(
                command=command,
                actor=actor,
                idempotency_key=key,
                request_hash=request_hash,
                now=self.clock(),
                promotion_id=self.id_factory("promotion"),
                idempotency_id=self.id_factory("idem"),
                audit_id=self.id_factory("audit"),
                authoring_revision_id=revision.id,
                planned_manifest_hash=plan.manifest_hash,
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if isinstance(claimed, PromotionRecord):
            return claimed
        attempt = claimed
        try:
            publication = await self.publisher.publish(
                attempt.revision,
                command.expected_release_id,
                actor.actor_id,
                planned_manifest_hash=attempt.promotion.planned_manifest_hash,
            )
        except (
            ContentReleaseHeadConflict,
            ContentImmutableVersionConflict,
            ContentVerifyFailed,
        ) as error:
            try:
                await self.repository.fail_promotion(attempt, error, now=self.clock())
            except Exception:
                raise AdminDependencyUnavailable() from None
            raise
        except AdminApiError as error:
            if error.retryable:
                raise
            try:
                await self.repository.fail_promotion(attempt, error, now=self.clock())
            except Exception:
                raise AdminDependencyUnavailable() from None
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        try:
            verification = await self.publisher.verify(
                publication.release_id,
                publication.manifest_hash,
            )
        except Exception:
            raise AdminDependencyUnavailable() from None
        try:
            return await self.repository.finalize_promotion(
                attempt,
                publication,
                verification,
                now=self.clock(),
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    async def get(self, promotion_id: str, actor: AdminPrincipal) -> PromotionRecord:
        if _IDENTIFIER.fullmatch(promotion_id) is None:
            raise PromotionNotFound()
        try:
            record = await self.repository.get_promotion(promotion_id)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if record is None:
            raise PromotionNotFound()
        return record

    async def reconcile(self, promotion_id: str, actor: AdminPrincipal) -> PromotionRecord:
        require_roles(actor, "PROMOTER", "PRODUCTION_PUBLISHER")
        if _IDENTIFIER.fullmatch(promotion_id) is None:
            raise PromotionNotFound()
        try:
            prepared = await self.repository.prepare_reconciliation(promotion_id, actor)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        promotion = prepared if isinstance(prepared, PromotionRecord) else prepared.promotion
        if promotion.environment != self.content_environment:
            raise _promotion_intent_conflict()
        if isinstance(prepared, PromotionRecord):
            return promotion
        if promotion.planned_manifest_hash is None:
            raise AdminDependencyUnavailable()
        try:
            snapshot = await self.publisher.recovery_snapshot(promotion.expected_release_id)
            if len(snapshot.successors) > 1:
                return await self.repository.fail_promotion(
                    prepared,
                    ContentReleaseHeadConflict(
                        promotion.expected_release_id,
                        snapshot.current_release_id,
                    ),
                    now=self.clock(),
                )
            if snapshot.successors:
                return await self._finalize_recovered_successor(
                    prepared,
                    snapshot.successors[0],
                )
            if snapshot.current_release_id != promotion.expected_release_id:
                return await self.repository.fail_promotion(
                    prepared,
                    ContentReleaseHeadConflict(
                        promotion.expected_release_id,
                        snapshot.current_release_id,
                    ),
                    now=self.clock(),
                )
            try:
                publication = await self.publisher.publish(
                    prepared.revision,
                    promotion.expected_release_id,
                    actor.actor_id,
                    planned_manifest_hash=promotion.planned_manifest_hash,
                )
            except ContentReleaseHeadConflict:
                raced = await self.publisher.recovery_snapshot(promotion.expected_release_id)
                if len(raced.successors) == 1:
                    return await self._finalize_recovered_successor(
                        prepared,
                        raced.successors[0],
                    )
                return await self.repository.fail_promotion(
                    prepared,
                    ContentReleaseHeadConflict(
                        promotion.expected_release_id,
                        raced.current_release_id,
                    ),
                    now=self.clock(),
                )
            except (ContentImmutableVersionConflict, ContentVerifyFailed) as error:
                return await self.repository.fail_promotion(
                    prepared,
                    error,
                    now=self.clock(),
                )
            if publication.manifest_hash != promotion.planned_manifest_hash:
                return await self.repository.fail_promotion(
                    prepared,
                    ContentImmutableVersionConflict(),
                    now=self.clock(),
                )
            return await self._finalize_recovered_successor(prepared, publication)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    async def _finalize_recovered_successor(
        self,
        attempt: PromotionAttempt,
        publication: PublicationResult,
    ) -> PromotionRecord:
        planned_manifest_hash = attempt.promotion.planned_manifest_hash
        if planned_manifest_hash is None:
            raise AdminDependencyUnavailable()
        if publication.manifest_hash != planned_manifest_hash:
            return await self.repository.fail_promotion(
                attempt,
                ContentImmutableVersionConflict(),
                now=self.clock(),
            )
        verification = await self.publisher.verify(
            publication.release_id,
            planned_manifest_hash,
        )
        return await self.repository.finalize_promotion(
            attempt,
            publication,
            verification,
            now=self.clock(),
        )

    async def content_head(self, actor: AdminPrincipal) -> str | None:
        try:
            return await self.publisher.current_head()
        except Exception:
            raise AdminDependencyUnavailable() from None


def _promotion_intent_conflict() -> AdminApiError:
    return AdminApiError(
        "PROMOTION_INTENT_CONFLICT",
        "배포 요청이 충돌합니다.",
        False,
        {},
        409,
    )


__all__ = [
    "PromotionAttempt",
    "PromotionCommand",
    "PromotionNotFound",
    "PromotionRecord",
    "PromotionRepository",
    "PromotionService",
    "PromotionState",
    "VerifyStatus",
]

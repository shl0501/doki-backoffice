"""Independent post-publication platform chapter synchronization."""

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
from app.domain.authoring import AdminDependencyUnavailable
from app.services.reviews import request_fingerprint

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


class PlatformSyncState(StrEnum):
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    SYNCED = "SYNCED"
    FAILED = "FAILED"


class PlatformSyncFailed(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "PLATFORM_SYNC_FAILED",
            "플랫폼 동기화에 실패했습니다.",
            True,
            {},
            503,
        )


@dataclass(frozen=True, slots=True)
class PlatformChapterSyncResult:
    character_uid: uuid.UUID
    synced: int


@dataclass(frozen=True, slots=True)
class PlatformSyncTarget:
    platform_character_id: int
    character_uid: uuid.UUID
    expected_synced: int


@dataclass(frozen=True, slots=True)
class PlatformSyncAttempt:
    promotion_id: str
    target: PlatformSyncTarget
    actor_id: str
    idempotency_id: str
    idempotency_key: str
    request_id: str | None


@dataclass(frozen=True, slots=True)
class PlatformSyncResult:
    promotion_id: str
    state: PlatformSyncState
    character_uid: uuid.UUID
    synced: int
    error_code: str | None
    synced_at: datetime | None


class PlatformSyncRepository(Protocol):
    async def claim_platform_sync(self, **values) -> PlatformSyncAttempt | PlatformSyncResult: ...

    async def complete_platform_sync(
        self,
        attempt: PlatformSyncAttempt,
        response: PlatformChapterSyncResult,
        *,
        now: datetime,
    ) -> PlatformSyncResult: ...

    async def fail_platform_sync(
        self,
        attempt: PlatformSyncAttempt,
        error: PlatformSyncFailed,
        *,
        now: datetime,
    ) -> None: ...


class PlatformSyncClient(Protocol):
    async def sync_character_chapters(
        self, platform_character_id: int
    ) -> PlatformChapterSyncResult: ...


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class PlatformSyncService:
    def __init__(
        self,
        repository: PlatformSyncRepository,
        client: PlatformSyncClient,
        *,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self.repository = repository
        self.client = client
        self.clock = clock
        self.id_factory = id_factory

    async def sync_platform(
        self,
        promotion_id: str,
        actor: AdminPrincipal,
        idempotency_key: str,
        *,
        request_id: str | None = None,
    ) -> PlatformSyncResult:
        require_roles(actor, "PROMOTER", "PRODUCTION_PUBLISHER")
        if _IDENTIFIER.fullmatch(promotion_id) is None:
            raise _input_invalid()
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key.strip()) <= 200:
            raise _input_invalid()
        key = idempotency_key.strip()
        request_hash = request_fingerprint(
            "SYNC_PLATFORM",
            actor.actor_id,
            promotion_id,
            {"promotionId": promotion_id},
        )
        try:
            claimed = await self.repository.claim_platform_sync(
                promotion_id=promotion_id,
                actor=actor,
                idempotency_key=key,
                request_hash=request_hash,
                idempotency_id=self.id_factory("idem"),
                audit_id=self.id_factory("audit"),
                request_id=request_id,
                now=self.clock(),
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if isinstance(claimed, PlatformSyncResult):
            return claimed
        try:
            response = await self.client.sync_character_chapters(
                claimed.target.platform_character_id
            )
            if (
                response.character_uid != claimed.target.character_uid
                or response.synced != claimed.target.expected_synced
            ):
                raise PlatformSyncFailed()
        except Exception as error:
            failure = error if isinstance(error, PlatformSyncFailed) else PlatformSyncFailed()
            try:
                await self.repository.fail_platform_sync(
                    claimed,
                    failure,
                    now=self.clock(),
                )
            except Exception:
                raise AdminDependencyUnavailable() from None
            raise failure from None
        try:
            return await self.repository.complete_platform_sync(
                claimed,
                response,
                now=self.clock(),
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None


def _input_invalid() -> AdminApiError:
    return AdminApiError("ADMIN_INPUT_INVALID", "입력값이 올바르지 않습니다.", False, {}, 422)


__all__ = [
    "PlatformChapterSyncResult",
    "PlatformSyncAttempt",
    "PlatformSyncFailed",
    "PlatformSyncRepository",
    "PlatformSyncResult",
    "PlatformSyncService",
    "PlatformSyncState",
    "PlatformSyncTarget",
]

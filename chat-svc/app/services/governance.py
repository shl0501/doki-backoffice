"""Bounded Admin queries and explicit, non-hierarchical RBAC changes."""

from __future__ import annotations

import base64
import binascii
import json
import re
import unicodedata
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from app.api.auth import AdminPrincipal, require_roles
from app.api.errors import KNOWN_ADMIN_ERRORS, AdminApiError
from app.domain.admin import DraftRecord
from app.domain.authoring import AdminDependencyUnavailable
from app.services.promotions import PromotionRecord
from app.services.reviews import request_fingerprint

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_CURSOR_LENGTH = 512
_MAX_CORRELATION_LENGTH = 200

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


class AdminRole(StrEnum):
    AUTHOR = "AUTHOR"
    REVIEWER = "REVIEWER"
    PROMOTER = "PROMOTER"
    PRODUCTION_PUBLISHER = "PRODUCTION_PUBLISHER"
    OWNER = "OWNER"


class PrincipalStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


@dataclass(frozen=True, slots=True)
class Principal:
    actor_id: str
    status: PrincipalStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class AuditEvent:
    id: str
    actor_id: str
    action: str
    target_type: str
    target_id: str
    request_id: str | None
    idempotency_key: str | None
    metadata: Mapping[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AuditFilters:
    actor_id: str | None = None
    action: str | None = None
    target_type: str | None = None
    target_id: str | None = None


@dataclass(frozen=True, slots=True)
class AdminPage[T]:
    items: tuple[T, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class RoleChangeResult:
    actor_id: str
    role: AdminRole


@dataclass(frozen=True, slots=True)
class PrincipalStatusResult:
    actor_id: str
    status: PrincipalStatus


class GovernanceRepository(Protocol):
    async def get_draft(self, draft_id: str) -> DraftRecord | None: ...

    async def list_drafts(
        self, *, limit: int, before: str | None
    ) -> tuple[DraftRecord, ...]: ...

    async def list_promotions(
        self, *, limit: int, before: str | None
    ) -> tuple[PromotionRecord, ...]: ...

    async def list_principals(
        self, *, limit: int, before: str | None
    ) -> tuple[Principal, ...]: ...

    async def list_audit(
        self,
        filters: AuditFilters,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[AuditEvent, ...]: ...

    async def change_role(self, **values: Any) -> Mapping[str, object]: ...

    async def change_principal_status(self, **values: Any) -> Mapping[str, object]: ...


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _error(code: str) -> AdminApiError:
    contract = KNOWN_ADMIN_ERRORS[code]
    return AdminApiError(code, contract.message, contract.retryable, {}, contract.status_code)


def _input_invalid() -> AdminApiError:
    return _error("ADMIN_INPUT_INVALID")


def _limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise _input_invalid()
    return value


def _identifier(value: object) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise _input_invalid()
    return value


def _bounded_text(value: object, *, maximum: int, trim: bool = False) -> str:
    if not isinstance(value, str):
        raise _input_invalid()
    bounded = value.strip() if trim else value
    if not 1 <= len(bounded) <= maximum or any(
        unicodedata.category(character).startswith("C") for character in bounded
    ):
        raise _input_invalid()
    return bounded


def _encode_cursor(kind: str, before: str) -> str:
    payload = json.dumps(
        {"kind": kind, "before": before},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None, *, kind: str) -> str | None:
    if cursor is None:
        return None
    try:
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= _MAX_CURSOR_LENGTH:
            raise ValueError
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True)
        value = json.loads(decoded.decode("utf-8"))
        if (
            type(value) is not dict
            or set(value) != {"kind", "before"}
            or value["kind"] != kind
            or _IDENTIFIER.fullmatch(value["before"]) is None
        ):
            raise ValueError
        return value["before"]
    except (binascii.Error, UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
        raise _input_invalid() from None


def _page[T](records: tuple[T, ...], *, limit: int, kind: str) -> AdminPage[T]:
    items = records[:limit]
    if len(records) <= limit or not items:
        return AdminPage(items, None)
    last = items[-1]
    before = last.actor_id if isinstance(last, Principal) else last.id  # type: ignore[attr-defined]
    return AdminPage(items, _encode_cursor(kind, before))


class GovernanceService:
    def __init__(
        self,
        repository: GovernanceRepository,
        *,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self.repository = repository
        self.clock = clock
        self.id_factory = id_factory

    async def get_draft(self, actor: AdminPrincipal, draft_id: str) -> DraftRecord:
        del actor
        bounded_id = _identifier(draft_id)
        try:
            result = await self.repository.get_draft(bounded_id)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        if result is None:
            raise _error("DRAFT_NOT_FOUND")
        return result

    async def list_drafts(
        self,
        actor: AdminPrincipal,
        *,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[DraftRecord]:
        del actor
        return await self._list("drafts", self.repository.list_drafts, limit, before)

    async def list_promotions(
        self,
        actor: AdminPrincipal,
        *,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[PromotionRecord]:
        del actor
        return await self._list("promotions", self.repository.list_promotions, limit, before)

    async def list_principals(
        self,
        actor: AdminPrincipal,
        *,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[Principal]:
        require_roles(actor, AdminRole.OWNER.value)
        return await self._list("principals", self.repository.list_principals, limit, before)

    async def list_audit(
        self,
        actor: AdminPrincipal,
        filters: AuditFilters,
        *,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[AuditEvent]:
        require_roles(actor, AdminRole.OWNER.value)
        for value in (
            filters.actor_id,
            filters.action,
            filters.target_type,
            filters.target_id,
        ):
            if value is not None:
                _identifier(value)
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind="audit")
        try:
            records = await self.repository.list_audit(
                filters,
                limit=bounded_limit + 1,
                before=decoded,
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        return _page(records, limit=bounded_limit, kind="audit")

    async def _list(self, kind: str, operation, limit: int, before: str | None):
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind=kind)
        try:
            records = await operation(limit=bounded_limit + 1, before=decoded)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        return _page(records, limit=bounded_limit, kind=kind)

    async def grant_role(self, actor: AdminPrincipal, **values: Any) -> RoleChangeResult:
        return await self._change_role(actor, grant=True, **values)

    async def revoke_role(self, actor: AdminPrincipal, **values: Any) -> RoleChangeResult:
        return await self._change_role(actor, grant=False, **values)

    async def _change_role(
        self,
        actor: AdminPrincipal,
        *,
        target_actor_id: str,
        role: AdminRole,
        reason: str,
        request_id: str,
        idempotency_key: str,
        grant: bool,
    ) -> RoleChangeResult:
        require_roles(actor, AdminRole.OWNER.value)
        target = _identifier(target_actor_id)
        if not isinstance(role, AdminRole):
            raise _input_invalid()
        bounded_reason = _bounded_text(reason, maximum=500, trim=True)
        bounded_request_id = _bounded_text(request_id, maximum=_MAX_CORRELATION_LENGTH)
        key = _bounded_text(idempotency_key, maximum=_MAX_CORRELATION_LENGTH, trim=True)
        action = "GRANT" if grant else "REVOKE"
        payload = {"action": action, "role": role.value, "reason": bounded_reason}
        request_hash = request_fingerprint(
            "CHANGE_ROLE",
            actor.actor_id,
            f"{target}:{role.value}:{action}",
            payload,
        )
        try:
            response = await self.repository.change_role(
                actor=actor,
                target_actor_id=target,
                role=role,
                grant=grant,
                reason=bounded_reason,
                request_id=bounded_request_id,
                idempotency_key=key,
                request_hash=request_hash,
                idempotency_id=self.id_factory("idem"),
                role_binding_id=self.id_factory("role"),
                audit_id=self.id_factory("audit"),
                now=self.clock(),
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        return RoleChangeResult(str(response["actorId"]), AdminRole(str(response["role"])))

    async def change_principal_status(
        self,
        actor: AdminPrincipal,
        *,
        target_actor_id: str,
        status: PrincipalStatus,
        reason: str,
        request_id: str,
        idempotency_key: str,
    ) -> PrincipalStatusResult:
        require_roles(actor, AdminRole.OWNER.value)
        target = _identifier(target_actor_id)
        if not isinstance(status, PrincipalStatus):
            raise _input_invalid()
        bounded_reason = _bounded_text(reason, maximum=500, trim=True)
        bounded_request_id = _bounded_text(request_id, maximum=_MAX_CORRELATION_LENGTH)
        key = _bounded_text(idempotency_key, maximum=_MAX_CORRELATION_LENGTH, trim=True)
        payload = {"status": status.value, "reason": bounded_reason}
        request_hash = request_fingerprint(
            "CHANGE_PRINCIPAL_STATUS", actor.actor_id, target, payload
        )
        try:
            response = await self.repository.change_principal_status(
                actor=actor,
                target_actor_id=target,
                status=status,
                reason=bounded_reason,
                request_id=bounded_request_id,
                idempotency_key=key,
                request_hash=request_hash,
                idempotency_id=self.id_factory("idem"),
                audit_id=self.id_factory("audit"),
                now=self.clock(),
            )
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None
        return PrincipalStatusResult(
            str(response["actorId"]), PrincipalStatus(str(response["status"]))
        )


__all__ = [
    "AdminPage",
    "AdminRole",
    "AuditEvent",
    "AuditFilters",
    "GovernanceRepository",
    "GovernanceService",
    "Principal",
    "PrincipalStatus",
    "PrincipalStatusResult",
    "RoleChangeResult",
]

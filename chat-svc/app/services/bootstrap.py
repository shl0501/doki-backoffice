"""Serialized, one-time bootstrap for the first active Admin OWNER."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.schema import audit_events, principals, role_bindings

_ACTOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


class BootstrapConfigurationError(RuntimeError):
    """The empty Admin database cannot be bootstrapped safely."""


class BootstrapDependencyUnavailable(RuntimeError):
    """The Admin database rejected or interrupted bootstrap."""


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


async def bootstrap_initial_owner(
    engine: AsyncEngine,
    owner_id: str | None,
    *,
    clock: Clock = _clock,
    id_factory: IdFactory = _id,
) -> None:
    """Create the first OWNER exactly once under a PostgreSQL table lock."""

    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("LOCK TABLE admin.principals IN SHARE ROW EXCLUSIVE MODE")
            )
            count = await connection.scalar(sa.select(sa.func.count()).select_from(principals))
            if count != 0:
                return
            if owner_id is None:
                raise BootstrapConfigurationError(
                    "RQC_ADMIN_BOOTSTRAP_OWNER_ID is required when Admin has no principals"
                )
            if _ACTOR_ID.fullmatch(owner_id) is None:
                raise BootstrapConfigurationError("RQC_ADMIN_BOOTSTRAP_OWNER_ID is invalid")
            now = clock()
            await connection.execute(
                sa.insert(principals).values(
                    actor_id=owner_id,
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                )
            )
            await connection.execute(
                sa.insert(role_bindings).values(
                    id=id_factory("role"),
                    actor_id=owner_id,
                    role="OWNER",
                    granted_by=owner_id,
                    granted_at=now,
                )
            )
            await connection.execute(
                sa.insert(audit_events).values(
                    id=id_factory("audit"),
                    actor_id=owner_id,
                    action="ROLE_GRANTED",
                    target_type="PRINCIPAL",
                    target_id=owner_id,
                    metadata={"actorId": owner_id, "role": "OWNER"},
                    created_at=now,
                )
            )
    except BootstrapConfigurationError:
        raise
    except Exception:
        raise BootstrapDependencyUnavailable("Admin bootstrap dependency is unavailable") from None


__all__ = [
    "BootstrapConfigurationError",
    "BootstrapDependencyUnavailable",
    "bootstrap_initial_owner",
]

"""Trusted bearer authentication backed by Admin principals and role bindings."""

from __future__ import annotations

import hmac
from dataclasses import dataclass

import sqlalchemy as sa
from fastapi import Header
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.errors import AdminApiError


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    actor_id: str
    roles: frozenset[str]


def _authentication_failed() -> AdminApiError:
    return AdminApiError(
        "ADMIN_AUTHENTICATION_FAILED",
        "관리자 인증에 실패했습니다.",
        False,
        {},
        401,
    )


async def verify_bearer_token(
    supplied_token: str,
    expected_token: str,
    actor_id: str,
    connection: AsyncConnection,
) -> AdminPrincipal:
    supplied_bytes = supplied_token.encode("utf-8") if supplied_token else b""
    expected_bytes = expected_token.encode("utf-8")
    if not supplied_bytes or not hmac.compare_digest(supplied_bytes, expected_bytes):
        raise _authentication_failed()
    bounded_actor_id = actor_id.strip()
    if not 1 <= len(bounded_actor_id) <= 128:
        raise _authentication_failed()

    try:
        result = await connection.execute(
            sa.text(
                """
                SELECT p.actor_id, p.status,
                       array_remove(array_agg(rb.role), NULL) AS roles
                FROM admin.principals AS p
                LEFT JOIN admin.role_bindings AS rb
                  ON rb.actor_id = p.actor_id AND rb.revoked_at IS NULL
                WHERE p.actor_id = :actor_id
                GROUP BY p.actor_id, p.status
                """
            ),
            {"actor_id": bounded_actor_id},
        )
        row = result.mappings().first()
    except Exception:
        raise AdminApiError(
            "ADMIN_DEPENDENCY_UNAVAILABLE",
            "관리자 서비스를 일시적으로 사용할 수 없습니다.",
            True,
            {},
            503,
        ) from None
    if row is None or row["status"] != "ACTIVE":
        raise _authentication_failed()
    return AdminPrincipal(actor_id=row["actor_id"], roles=frozenset(row["roles"] or ()))


def bearer_token(authorization: str | None = Header(default=None)) -> str:
    if authorization is None:
        raise _authentication_failed()
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise _authentication_failed()
    return token.strip()


def require_roles(principal: AdminPrincipal, *allowed_roles: str) -> None:
    if not principal.roles.intersection(allowed_roles):
        raise AdminApiError(
            "ADMIN_FORBIDDEN",
            "이 작업을 수행할 권한이 없습니다.",
            False,
            {},
            403,
        )


__all__ = ["AdminPrincipal", "bearer_token", "require_roles", "verify_bearer_token"]

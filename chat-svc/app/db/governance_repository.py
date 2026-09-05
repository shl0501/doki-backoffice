"""PostgreSQL persistence for bounded Admin queries and atomic RBAC changes."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.api.auth import AdminPrincipal
from app.api.errors import KNOWN_ADMIN_ERRORS, AdminApiError
from app.db.schema import (
    audit_events,
    content_drafts,
    environment_promotions,
    idempotency_records,
    principals,
    role_bindings,
)
from app.domain.admin import DraftRecord
from app.domain.authoring import AdminDependencyUnavailable
from app.services.governance import (
    AdminRole,
    AuditEvent,
    AuditFilters,
    Principal,
    PrincipalStatus,
)
from app.services.promotions import PromotionRecord

_RBAC_LOCK_KEY = 7_166_032_586_530_763_096


def _error(code: str) -> AdminApiError:
    contract = KNOWN_ADMIN_ERRORS[code]
    return AdminApiError(code, contract.message, contract.retryable, {}, contract.status_code)


class SqlGovernanceRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def get_draft(self, draft_id: str) -> DraftRecord | None:
        try:
            async with self.engine.connect() as connection:
                row = (
                    (
                        await connection.execute(
                            sa.select(content_drafts).where(content_drafts.c.id == draft_id)
                        )
                    )
                    .mappings()
                    .first()
                )
            return None if row is None else DraftRecord.from_record(row)
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    async def list_drafts(
        self, *, limit: int, before: str | None
    ) -> tuple[DraftRecord, ...]:
        rows = await self._page(content_drafts, content_drafts.c.id, limit=limit, before=before)
        return tuple(DraftRecord.from_record(row) for row in rows)

    async def list_promotions(
        self, *, limit: int, before: str | None
    ) -> tuple[PromotionRecord, ...]:
        rows = await self._page(
            environment_promotions,
            environment_promotions.c.id,
            limit=limit,
            before=before,
        )
        return tuple(PromotionRecord.from_record(row) for row in rows)

    async def list_principals(
        self, *, limit: int, before: str | None
    ) -> tuple[Principal, ...]:
        rows = await self._page(principals, principals.c.actor_id, limit=limit, before=before)
        return tuple(
            Principal(
                actor_id=row["actor_id"],
                status=PrincipalStatus(row["status"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        )

    async def list_audit(
        self,
        filters: AuditFilters,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[AuditEvent, ...]:
        conditions = []
        for column, value in (
            (audit_events.c.actor_id, filters.actor_id),
            (audit_events.c.action, filters.action),
            (audit_events.c.target_type, filters.target_type),
            (audit_events.c.target_id, filters.target_id),
        ):
            if value is not None:
                conditions.append(column == value)
        rows = await self._page(
            audit_events,
            audit_events.c.id,
            limit=limit,
            before=before,
            conditions=conditions,
        )
        return tuple(
            AuditEvent(
                id=row["id"],
                actor_id=row["actor_id"],
                action=row["action"],
                target_type=row["target_type"],
                target_id=row["target_id"],
                request_id=row.get("request_id"),
                idempotency_key=row.get("idempotency_key"),
                metadata=row["metadata"],
                created_at=row["created_at"],
            )
            for row in rows
        )

    async def _page(
        self,
        table: sa.Table,
        id_column: sa.Column,
        *,
        limit: int,
        before: str | None,
        conditions: list[sa.ColumnElement[bool]] | None = None,
    ) -> tuple[Mapping[str, Any], ...]:
        if not 1 <= limit <= 101:
            raise ValueError("limit must be between 1 and 101")
        query = sa.select(table)
        if conditions:
            query = query.where(*conditions)
        if before is not None:
            cursor_time = sa.select(table.c.created_at).where(id_column == before).scalar_subquery()
            query = query.where(
                sa.tuple_(table.c.created_at, id_column)
                < sa.tuple_(cursor_time, sa.literal(before))
            )
        query = query.order_by(table.c.created_at.desc(), id_column.desc()).limit(limit)
        try:
            async with self.engine.connect() as connection:
                result = await connection.execute(query)
                return tuple(result.mappings())
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    async def change_role(
        self,
        *,
        actor: AdminPrincipal,
        target_actor_id: str,
        role: AdminRole,
        grant: bool,
        reason: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        idempotency_id: str,
        role_binding_id: str,
        audit_id: str,
        now: datetime,
    ) -> Mapping[str, object]:
        try:
            async with self.engine.begin() as connection:
                await self._lock_and_authorize_owner(connection, actor.actor_id)
                replay = await self._claim_idempotency(
                    connection,
                    actor_id=actor.actor_id,
                    operation="CHANGE_ROLE",
                    key=idempotency_key,
                    request_hash=request_hash,
                    claim_id=idempotency_id,
                    now=now,
                )
                if replay is not None:
                    return replay
                principal = await self._principal(connection, target_actor_id, for_update=True)
                binding = await self._active_binding(
                    connection, target_actor_id, role, for_update=True
                )
                if grant:
                    if binding is not None:
                        raise _error("ROLE_BINDING_CONFLICT")
                    if principal is None:
                        await connection.execute(
                            sa.insert(principals).values(
                                actor_id=target_actor_id,
                                status=PrincipalStatus.ACTIVE.value,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                    await connection.execute(
                        sa.insert(role_bindings).values(
                            id=role_binding_id,
                            actor_id=target_actor_id,
                            role=role.value,
                            granted_by=actor.actor_id,
                            granted_at=now,
                        )
                    )
                    audit_action = "ROLE_GRANTED"
                else:
                    if principal is None:
                        raise _error("PRINCIPAL_NOT_FOUND")
                    if binding is None:
                        raise _error("ROLE_BINDING_NOT_FOUND")
                    if (
                        role is AdminRole.OWNER
                        and principal.status is PrincipalStatus.ACTIVE
                        and await self._active_owner_count(connection) <= 1
                    ):
                        raise _error("LAST_ACTIVE_OWNER_CONFLICT")
                    updated = await connection.execute(
                        sa.update(role_bindings)
                        .where(
                            role_bindings.c.id == binding["id"],
                            role_bindings.c.revoked_at.is_(None),
                        )
                        .values(revoked_by=actor.actor_id, revoked_at=now)
                    )
                    if updated.rowcount != 1:
                        raise AdminDependencyUnavailable()
                    audit_action = "ROLE_REVOKED"
                response: Mapping[str, object] = {
                    "actorId": target_actor_id,
                    "role": role.value,
                }
                await self._append_audit(
                    connection,
                    audit_id=audit_id,
                    actor_id=actor.actor_id,
                    action=audit_action,
                    target_id=target_actor_id,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    metadata=response,
                    now=now,
                )
                await self._complete_idempotency(
                    connection,
                    claim_id=idempotency_id,
                    response=response,
                    resource_id=target_actor_id,
                    now=now,
                )
                return response
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    async def change_principal_status(
        self,
        *,
        actor: AdminPrincipal,
        target_actor_id: str,
        status: PrincipalStatus,
        reason: str,
        request_id: str,
        idempotency_key: str,
        request_hash: str,
        idempotency_id: str,
        audit_id: str,
        now: datetime,
    ) -> Mapping[str, object]:
        del reason
        try:
            async with self.engine.begin() as connection:
                await self._lock_and_authorize_owner(connection, actor.actor_id)
                replay = await self._claim_idempotency(
                    connection,
                    actor_id=actor.actor_id,
                    operation="CHANGE_PRINCIPAL_STATUS",
                    key=idempotency_key,
                    request_hash=request_hash,
                    claim_id=idempotency_id,
                    now=now,
                )
                if replay is not None:
                    return replay
                principal = await self._principal(connection, target_actor_id, for_update=True)
                if principal is None:
                    raise _error("PRINCIPAL_NOT_FOUND")
                if principal.status is status:
                    raise _error("PRINCIPAL_STATUS_CONFLICT")
                if (
                    status is PrincipalStatus.INACTIVE
                    and await self._active_binding(
                        connection,
                        target_actor_id,
                        AdminRole.OWNER,
                        for_update=True,
                    )
                    is not None
                    and await self._active_owner_count(connection) <= 1
                ):
                    raise _error("LAST_ACTIVE_OWNER_CONFLICT")
                updated = await connection.execute(
                    sa.update(principals)
                    .where(principals.c.actor_id == target_actor_id)
                    .values(status=status.value, updated_at=now)
                )
                if updated.rowcount != 1:
                    raise AdminDependencyUnavailable()
                response: Mapping[str, object] = {
                    "actorId": target_actor_id,
                    "status": status.value,
                }
                await self._append_audit(
                    connection,
                    audit_id=audit_id,
                    actor_id=actor.actor_id,
                    action=(
                        "PRINCIPAL_ACTIVATED"
                        if status is PrincipalStatus.ACTIVE
                        else "PRINCIPAL_DEACTIVATED"
                    ),
                    target_id=target_actor_id,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    metadata=response,
                    now=now,
                )
                await self._complete_idempotency(
                    connection,
                    claim_id=idempotency_id,
                    response=response,
                    resource_id=target_actor_id,
                    now=now,
                )
                return response
        except AdminApiError:
            raise
        except Exception:
            raise AdminDependencyUnavailable() from None

    @staticmethod
    async def _lock_and_authorize_owner(connection: AsyncConnection, actor_id: str) -> None:
        await connection.execute(
            sa.text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _RBAC_LOCK_KEY},
        )
        active = await connection.scalar(
            sa.select(sa.literal(True))
            .select_from(
                principals.join(
                    role_bindings,
                    principals.c.actor_id == role_bindings.c.actor_id,
                )
            )
            .where(
                principals.c.actor_id == actor_id,
                principals.c.status == PrincipalStatus.ACTIVE.value,
                role_bindings.c.role == AdminRole.OWNER.value,
                role_bindings.c.revoked_at.is_(None),
            )
            .limit(1)
        )
        if active is not True:
            raise _error("ADMIN_FORBIDDEN")

    @staticmethod
    async def _principal(
        connection: AsyncConnection,
        actor_id: str,
        *,
        for_update: bool,
    ) -> Principal | None:
        query = sa.select(principals).where(principals.c.actor_id == actor_id)
        if for_update:
            query = query.with_for_update()
        row = (await connection.execute(query)).mappings().first()
        if row is None:
            return None
        return Principal(
            actor_id=row["actor_id"],
            status=PrincipalStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    async def _active_binding(
        connection: AsyncConnection,
        actor_id: str,
        role: AdminRole,
        *,
        for_update: bool,
    ) -> Mapping[str, Any] | None:
        query = sa.select(role_bindings).where(
            role_bindings.c.actor_id == actor_id,
            role_bindings.c.role == role.value,
            role_bindings.c.revoked_at.is_(None),
        )
        if for_update:
            query = query.with_for_update()
        return (await connection.execute(query)).mappings().first()

    @staticmethod
    async def _active_owner_count(connection: AsyncConnection) -> int:
        return int(
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(
                    principals.join(
                        role_bindings,
                        principals.c.actor_id == role_bindings.c.actor_id,
                    )
                )
                .where(
                    principals.c.status == PrincipalStatus.ACTIVE.value,
                    role_bindings.c.role == AdminRole.OWNER.value,
                    role_bindings.c.revoked_at.is_(None),
                )
            )
        )

    @staticmethod
    async def _claim_idempotency(
        connection: AsyncConnection,
        *,
        actor_id: str,
        operation: str,
        key: str,
        request_hash: str,
        claim_id: str,
        now: datetime,
    ) -> Mapping[str, object] | None:
        inserted = (
            await connection.execute(
                pg_insert(idempotency_records)
                .values(
                    id=claim_id,
                    actor_id=actor_id,
                    operation=operation,
                    idempotency_key=key,
                    request_hash=request_hash,
                    state="IN_PROGRESS",
                    created_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        idempotency_records.c.actor_id,
                        idempotency_records.c.operation,
                        idempotency_records.c.idempotency_key,
                    ]
                )
                .returning(idempotency_records.c.id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            return None
        row = (
            (
                await connection.execute(
                    sa.select(idempotency_records)
                    .where(
                        idempotency_records.c.actor_id == actor_id,
                        idempotency_records.c.operation == operation,
                        idempotency_records.c.idempotency_key == key,
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AdminDependencyUnavailable()
        if row["request_hash"] != request_hash:
            raise _error("IDEMPOTENCY_KEY_REUSED")
        response = row.get("response_body")
        if row["state"] != "COMPLETED" or not isinstance(response, Mapping):
            raise _error("IDEMPOTENCY_IN_PROGRESS")
        return response

    @staticmethod
    async def _append_audit(
        connection: AsyncConnection,
        *,
        audit_id: str,
        actor_id: str,
        action: str,
        target_id: str,
        request_id: str,
        idempotency_key: str,
        metadata: Mapping[str, object],
        now: datetime,
    ) -> None:
        await connection.execute(
            sa.insert(audit_events).values(
                id=audit_id,
                actor_id=actor_id,
                action=action,
                target_type="PRINCIPAL",
                target_id=target_id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                metadata=dict(metadata),
                created_at=now,
            )
        )

    @staticmethod
    async def _complete_idempotency(
        connection: AsyncConnection,
        *,
        claim_id: str,
        response: Mapping[str, object],
        resource_id: str,
        now: datetime,
    ) -> None:
        result = await connection.execute(
            sa.update(idempotency_records)
            .where(
                idempotency_records.c.id == claim_id,
                idempotency_records.c.state == "IN_PROGRESS",
            )
            .values(
                state="COMPLETED",
                status_code=200,
                response_body=dict(response),
                resource_type="PRINCIPAL",
                resource_id=resource_id,
                completed_at=now,
            )
        )
        if result.rowcount != 1:
            raise AdminDependencyUnavailable()


__all__ = ["SqlGovernanceRepository"]

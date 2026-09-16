"""PostgreSQL access: SQLAlchemy Core ``text()`` over asyncpg.

Port of the pool helpers in ``backoffice/backend/store/pg-catalog.mjs``:

- :meth:`Database.query` — one statement on a pooled connection in autocommit mode
  (``pool.query``);
- :meth:`Database.transaction` — ``begin … commit``, rolled back when the work raises;
- :meth:`Database.with_session_advisory_lock` — pins ONE connection, takes a session advisory lock
  with ``pg_try_advisory_lock`` (contention returns ``locked=False`` at once, no waiting), runs
  short local transactions on that same connection and never leaves a transaction open between
  them, so remote calls made by the work run outside any transaction. If the unlock cannot be
  confirmed the connection is invalidated instead of going back to the pool.

Rows come back as plain dicts; UUID columns are strings like node-postgres returned them.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

Row = dict[str, Any]
Params = Mapping[str, Any]
Statement = tuple[str, Params | None]

LOCK_SQL = "select pg_try_advisory_lock(hashtextextended(:lock_key, 0)) as locked"
UNLOCK_SQL = "select pg_advisory_unlock(hashtextextended(:lock_key, 0)) as unlocked"
_POSTGRES_SCHEMES = {"postgres", "postgresql", "postgresql+asyncpg"}


class Query(Protocol):
    async def __call__(self, sql: str, params: Params | None = None) -> list[Row]: ...


class Executor(Protocol):
    """What repositories need: plain statements, a batch of reads and a transaction."""

    async def query(self, sql: str, params: Params | None = None) -> list[Row]: ...

    async def query_many(self, *statements: Statement) -> list[list[Row]]: ...

    async def transaction[T](self, work: Callable[[Query], Awaitable[T]]) -> T: ...


@dataclass(frozen=True)
class LockResult[T]:
    locked: bool
    value: T | None = None


def to_async_database_url(raw: str) -> str:
    """``postgres://…`` (node-postgres form) → ``postgresql+asyncpg://…`` for SQLAlchemy."""

    parts = urlsplit(raw)
    if parts.scheme.lower() not in _POSTGRES_SCHEMES:
        # Never echo the URL: it carries the password.
        raise ValueError("DATABASE_URL must use the postgres:// or postgresql:// scheme")
    # asyncpg takes `ssl` where libpq URLs say `sslmode`.
    query = [
        ("ssl" if key == "sslmode" else key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(query), ""))


def to_asyncpg_dsn(raw: str) -> str:
    """DSN for a direct ``asyncpg.connect`` (asyncpg reads libpq URLs itself)."""

    parts = urlsplit(raw)
    if parts.scheme.lower() not in _POSTGRES_SCHEMES:
        raise ValueError("DATABASE_URL must use the postgres:// or postgresql:// scheme")
    return urlunsplit(("postgresql", parts.netloc, parts.path, parts.query, parts.fragment))


def sqlstate(error: BaseException) -> str | None:
    """PostgreSQL SQLSTATE of a driver error (``23505`` unique violation, …)."""

    for candidate in (error, getattr(error, "orig", None), error.__cause__):
        code = getattr(candidate, "sqlstate", None) or getattr(candidate, "pgcode", None)
        if code:
            return str(code)
    return None


@lru_cache(maxsize=1024)
def _clause(sql: str) -> TextClause:
    return text(sql)


def _plain(value: Any) -> Any:
    return str(value) if isinstance(value, uuid.UUID) else value


async def execute(conn: AsyncConnection, sql: str, params: Params | None = None) -> list[Row]:
    result = await conn.execute(_clause(sql), dict(params or {}))
    if not result.returns_rows:
        return []
    return [{key: _plain(value) for key, value in row.items()} for row in result.mappings().all()]


def _bound_query(conn: AsyncConnection) -> Query:
    async def query(sql: str, params: Params | None = None) -> list[Row]:
        return await execute(conn, sql, params)

    return query


class Database:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    @classmethod
    def from_url(cls, url: str, *, pool_size: int) -> "Database":
        engine = create_async_engine(
            to_async_database_url(url),
            pool_size=pool_size,
            max_overflow=0,
            pool_pre_ping=True,
            # Keep bound values (request bodies, tokens) out of exception messages and logs.
            hide_parameters=True,
        )
        return cls(engine)

    async def query(self, sql: str, params: Params | None = None) -> list[Row]:
        async with self.engine.connect() as conn:
            autocommit = await conn.execution_options(isolation_level="AUTOCOMMIT")
            return await execute(autocommit, sql, params)

    async def query_many(self, *statements: Statement) -> list[list[Row]]:
        return list(await asyncio.gather(*(self.query(sql, params) for sql, params in statements)))

    async def transaction[T](self, work: Callable[[Query], Awaitable[T]]) -> T:
        async with self.engine.begin() as conn:
            return await work(_bound_query(conn))

    async def with_session_advisory_lock[T](
        self, lock_key: str, work: Callable[["PinnedSession"], Awaitable[T]]
    ) -> LockResult[T]:
        async with self.engine.connect() as conn:
            return await PinnedSession(conn).run_locked(lock_key, work)

    async def dispose(self) -> None:
        await self.engine.dispose()


class PinnedSession:
    """One connection for a whole advisory-lock session. Implements :class:`Executor`."""

    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
        self._in_transaction = False
        self.discard = False

    async def _rollback_quietly(self) -> None:
        try:
            await self._conn.rollback()
        except Exception:  # noqa: BLE001 - an unconfirmed rollback retires the connection
            self.discard = True

    async def query(self, sql: str, params: Params | None = None) -> list[Row]:
        if self._in_transaction:
            raise RuntimeError("inside a transaction use the query handed to the work")
        try:
            rows = await execute(self._conn, sql, params)
            # End SQLAlchemy's implicit transaction right away: nothing stays open afterwards.
            await self._conn.commit()
        except BaseException:
            await self._rollback_quietly()
            raise
        return rows

    async def query_many(self, *statements: Statement) -> list[list[Row]]:
        # One connection runs one statement at a time.
        return [await self.query(sql, params) for sql, params in statements]

    async def transaction[T](self, work: Callable[[Query], Awaitable[T]]) -> T:
        if self._in_transaction:
            raise RuntimeError("nested transactions are not supported on a pinned session")
        self._in_transaction = True
        try:
            await self._conn.begin()
            try:
                result = await work(_bound_query(self._conn))
                await self._conn.commit()
            except BaseException:
                await self._rollback_quietly()
                raise
            return result
        finally:
            self._in_transaction = False

    async def run_locked[T](
        self, lock_key: str, work: Callable[["PinnedSession"], Awaitable[T]]
    ) -> LockResult[T]:
        rows = await self.query(LOCK_SQL, {"lock_key": lock_key})
        if not (rows and rows[0].get("locked")):
            return LockResult(locked=False)
        try:
            return LockResult(locked=True, value=await work(self))
        finally:
            await self._unlock(lock_key)
            if self.discard:
                try:
                    await self._conn.invalidate()
                except Exception:  # noqa: BLE001 - the connection is being thrown away anyway
                    pass

    async def _unlock(self, lock_key: str) -> None:
        try:
            rows = await self.query(UNLOCK_SQL, {"lock_key": lock_key})
        except Exception:  # noqa: BLE001 - an unconfirmed unlock retires the connection
            self.discard = True
            return
        if not (rows and rows[0].get("unlocked")):
            self.discard = True

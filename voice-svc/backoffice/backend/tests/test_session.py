"""PinnedSession (advisory-lock session) against a fake SQLAlchemy connection."""

import uuid
from typing import Any

import pytest

from app.db.session import PinnedSession, sqlstate


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]] | None) -> None:
        self._rows = rows or []
        self.returns_rows = rows is not None

    def mappings(self) -> "FakeResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class FakeConnection:
    def __init__(
        self,
        *,
        locked: bool = True,
        unlocked: bool = True,
        unlock_error: bool = False,
        rollback_error: bool = False,
    ) -> None:
        self.locked = locked
        self.unlocked = unlocked
        self.unlock_error = unlock_error
        self.rollback_error = rollback_error
        self.log: list[str] = []

    async def execute(self, clause: Any, params: dict[str, Any]) -> FakeResult:
        sql = str(clause)
        if "pg_try_advisory_lock" in sql:
            self.log.append(f"lock:{params['lock_key']}")
            return FakeResult([{"locked": self.locked}])
        if "pg_advisory_unlock" in sql:
            self.log.append(f"unlock:{params['lock_key']}")
            if self.unlock_error:
                raise ConnectionError("connection lost")
            return FakeResult([{"unlocked": self.unlocked}])
        self.log.append(f"execute:{sql}")
        if "fail" in sql:
            raise RuntimeError("statement failed")
        if sql.startswith("update"):
            return FakeResult(None)
        return FakeResult([{"id": uuid.UUID("61a12029-bc92-4753-97b5-1eb3c71b962c")}])

    async def commit(self) -> None:
        self.log.append("commit")

    async def rollback(self) -> None:
        self.log.append("rollback")
        if self.rollback_error:
            raise ConnectionError("rollback failed")

    async def begin(self) -> None:
        self.log.append("begin")

    async def invalidate(self) -> None:
        self.log.append("invalidate")


async def test_contention_returns_unlocked_without_running_the_work() -> None:
    conn = FakeConnection(locked=False)
    calls: list[str] = []

    async def work(_session: PinnedSession) -> str:
        calls.append("ran")
        return "value"

    result = await PinnedSession(conn).run_locked("voice-publication:x", work)  # type: ignore[arg-type]

    assert (result.locked, result.value) == (False, None)
    assert calls == []
    assert conn.log == ["lock:voice-publication:x", "commit"]


async def test_locked_work_reuses_the_connection_and_leaves_no_transaction_open() -> None:
    conn = FakeConnection()

    async def work(session: PinnedSession) -> Any:
        rows = await session.query("select id from voices")

        async def tx_work(tx: Any) -> Any:
            await tx("update voices set name='x'")
            return await tx("select id from voices")

        tx_rows = await session.transaction(tx_work)
        return rows, tx_rows

    result = await PinnedSession(conn).run_locked("k", work)  # type: ignore[arg-type]

    assert result.locked is True
    rows, tx_rows = result.value
    # UUID columns come back as strings, like node-postgres.
    assert rows == [{"id": "61a12029-bc92-4753-97b5-1eb3c71b962c"}] == tx_rows
    assert conn.log == [
        "lock:k",
        "commit",
        "execute:select id from voices",
        "commit",
        "begin",
        "execute:update voices set name='x'",
        "execute:select id from voices",
        "commit",
        "unlock:k",
        "commit",
    ]


async def test_failing_work_still_unlocks_and_keeps_the_connection() -> None:
    conn = FakeConnection()

    async def work(_session: PinnedSession) -> None:
        raise ValueError("remote call failed")

    with pytest.raises(ValueError):
        await PinnedSession(conn).run_locked("k", work)  # type: ignore[arg-type]
    assert conn.log[-2:] == ["unlock:k", "commit"]
    assert "invalidate" not in conn.log


@pytest.mark.parametrize("options", [{"unlocked": False}, {"unlock_error": True}])
async def test_unconfirmed_unlock_invalidates_the_connection(options: dict[str, bool]) -> None:
    conn = FakeConnection(**options)

    async def work(_session: PinnedSession) -> str:
        return "done"

    result = await PinnedSession(conn).run_locked("k", work)  # type: ignore[arg-type]
    assert result.value == "done"
    assert conn.log[-1] == "invalidate"


async def test_failed_rollback_retires_the_connection() -> None:
    conn = FakeConnection(rollback_error=True)

    async def work(session: PinnedSession) -> None:
        async def tx_work(tx: Any) -> None:
            await tx("select fail")

        await session.transaction(tx_work)

    with pytest.raises(RuntimeError, match="statement failed"):
        await PinnedSession(conn).run_locked("k", work)  # type: ignore[arg-type]
    assert "rollback" in conn.log
    assert conn.log[-1] == "invalidate"


async def test_failed_plain_statement_is_rolled_back() -> None:
    conn = FakeConnection()
    session = PinnedSession(conn)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        await session.query("select fail")
    assert conn.log == ["execute:select fail", "rollback"]
    assert session.discard is False


async def test_nested_transactions_and_plain_queries_inside_a_transaction_are_refused() -> None:
    session = PinnedSession(FakeConnection())  # type: ignore[arg-type]

    async def nested(_tx: Any) -> None:
        async def inner(_inner: Any) -> None:
            return None

        await session.transaction(inner)

    with pytest.raises(RuntimeError, match="nested"):
        await session.transaction(nested)

    async def plain(_tx: Any) -> None:
        await session.query("select 1")

    with pytest.raises(RuntimeError, match="inside a transaction"):
        await session.transaction(plain)


def test_sqlstate_reads_driver_errors() -> None:
    class Driver(Exception):
        sqlstate = "23505"

    class Wrapped(Exception):
        def __init__(self) -> None:
            super().__init__("wrapped")
            self.orig = Driver()

    assert sqlstate(Wrapped()) == "23505"
    assert sqlstate(ValueError()) is None

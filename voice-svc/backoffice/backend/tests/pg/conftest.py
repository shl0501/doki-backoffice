"""Fixtures for PostgreSQL integration tests (``pytest -m pg``).

Everything here is skipped unless ``VOICE_BACKOFFICE_TEST_DATABASE_URL`` points at a disposable
local database (see ``safety.py``). The copied schema is applied once per session, and every test
starts from truncated tables.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from app.commands.db_apply import apply_schema, schema_files
from app.db.session import Database, to_asyncpg_dsn
from tests.pg.safety import OPT_IN, PgTestTarget, parse_pg_test_url

_PG_DIR = Path(__file__).resolve().parent
TRUNCATE = (
    "truncate table runs, generation_jobs, generation_runners, voices, emotion_script_lines cascade"
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if _PG_DIR in Path(str(item.fspath)).resolve().parents:
            item.add_marker(pytest.mark.pg)


async def _connect(target: PgTestTarget) -> Any:
    import asyncpg

    conn = await asyncpg.connect(to_asyncpg_dsn(target.url))
    identity = await conn.fetchrow("select current_database() as database, current_user as owner")
    if (identity["database"], identity["owner"]) != (target.database, target.owner):
        await conn.close()
        raise RuntimeError(f"{OPT_IN} connected to an unexpected database or user")
    return conn


class _Discard:
    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        return None


@pytest.fixture(scope="session")
def pg_target() -> PgTestTarget:
    raw = os.environ.get(OPT_IN)
    if not raw:
        pytest.skip(f"{OPT_IN} is not set")
    target = parse_pg_test_url(raw)

    async def prepare() -> None:
        conn = await _connect(target)
        await conn.close()
        await apply_schema(target.url, schema_files(), out=_Discard())  # type: ignore[arg-type]

    asyncio.run(prepare())
    return target


@pytest.fixture
async def owner(pg_target: PgTestTarget) -> AsyncIterator[Any]:
    """A direct connection as the test owner; tables are truncated before each test."""

    conn = await _connect(pg_target)
    await conn.execute(TRUNCATE)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def database(pg_target: PgTestTarget, owner: Any) -> AsyncIterator[Database]:
    db = Database.from_url(pg_target.url, pool_size=4)
    try:
        yield db
    finally:
        await db.dispose()


async def open_transactions(owner: Any) -> int:
    """Other sessions of the test user currently inside a transaction."""

    return await owner.fetchval(
        """select count(*)::int from pg_stat_activity
            where datname=current_database() and usename=current_user
              and pid<>pg_backend_pid() and xact_start is not null"""
    )

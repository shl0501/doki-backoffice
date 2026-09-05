from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.pg_safety import UnsafeDestructiveDatabase, require_destructive_test_database

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def guard_engine() -> AsyncIterator[tuple[str, AsyncEngine]]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    engine = create_async_engine(database_url)
    try:
        yield database_url, engine
    finally:
        await engine.dispose()


async def test_destructive_pg_guard_requires_explicit_opt_in(
    guard_engine: tuple[str, AsyncEngine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url, engine = guard_engine
    monkeypatch.delenv("RQC_ALLOW_DESTRUCTIVE_TEST_DB", raising=False)

    with pytest.raises(UnsafeDestructiveDatabase, match="explicit opt-in"):
        await require_destructive_test_database(database_url, engine)


async def test_destructive_pg_guard_rejects_common_database_with_opt_in(
    guard_engine: tuple[str, AsyncEngine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url, engine = guard_engine
    monkeypatch.setenv("RQC_ALLOW_DESTRUCTIVE_TEST_DB", "1")
    unsafe_url = make_url(database_url).set(database="relationship_quest_content")

    with pytest.raises(UnsafeDestructiveDatabase, match="test-only pattern"):
        await require_destructive_test_database(str(unsafe_url), engine)


async def test_destructive_pg_guard_verifies_live_database_identity(
    guard_engine: tuple[str, AsyncEngine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url, engine = guard_engine
    monkeypatch.setenv("RQC_ALLOW_DESTRUCTIVE_TEST_DB", "1")
    spoofed_url = make_url(database_url).set(database="rqc_test_spoofed")

    with pytest.raises(UnsafeDestructiveDatabase, match="live database identity"):
        await require_destructive_test_database(str(spoofed_url), engine)


async def test_destructive_pg_guard_accepts_opted_in_matching_test_database(
    guard_engine: tuple[str, AsyncEngine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url, engine = guard_engine
    monkeypatch.setenv("RQC_ALLOW_DESTRUCTIVE_TEST_DB", "1")

    await require_destructive_test_database(database_url, engine)

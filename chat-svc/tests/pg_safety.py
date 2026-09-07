"""Fail-closed guard for PostgreSQL tests that recreate schemas."""

from __future__ import annotations

import os
import re

import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

_TEST_DATABASE = re.compile(r"rqc_test_[a-z0-9][a-z0-9_]{0,62}\Z")
_DESTRUCTIVE_OPT_IN = "RQC_ALLOW_DESTRUCTIVE_TEST_DB"


class UnsafeDestructiveDatabase(RuntimeError):
    """The live database did not satisfy every destructive-test interlock."""


async def require_destructive_test_database(
    database_url: str,
    engine: AsyncEngine,
) -> None:
    """Verify explicit consent and both configured and live database identities."""

    if os.environ.get(_DESTRUCTIVE_OPT_IN) != "1":
        raise UnsafeDestructiveDatabase(
            f"destructive PostgreSQL tests require explicit opt-in via {_DESTRUCTIVE_OPT_IN}=1"
        )
    configured_database = make_url(database_url).database
    if configured_database is None or _TEST_DATABASE.fullmatch(configured_database) is None:
        raise UnsafeDestructiveDatabase(
            "configured database name must match the test-only pattern rqc_test_*"
        )
    async with engine.connect() as connection:
        live_database = await connection.scalar(sa.text("SELECT current_database()"))
    if live_database != configured_database:
        raise UnsafeDestructiveDatabase(
            "configured and live database identity differ; refusing destructive DDL"
        )
    if not isinstance(live_database, str) or _TEST_DATABASE.fullmatch(live_database) is None:
        raise UnsafeDestructiveDatabase(
            "live database name must match the test-only pattern rqc_test_*"
        )


__all__ = ["UnsafeDestructiveDatabase", "require_destructive_test_database"]

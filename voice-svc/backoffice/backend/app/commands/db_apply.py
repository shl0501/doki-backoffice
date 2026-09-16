"""``db-apply``: apply ``app/db/schema/*.sql`` (port of ``commands/apply-database.mjs``).

Files run in a fixed priority order (parents first), then by name. Every file is idempotent
(``create … if not exists``, ``create or replace view``), so re-running is safe. Each file is sent
as one simple-protocol script on a single direct connection, like the legacy ``pg.Client``.
"""

from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, TextIO

from app.db.session import to_asyncpg_dsn
from app.resources import SCHEMA_DIR

PRIORITY = (
    "runs.sql",
    "run-lines.sql",
    "run-blind-mappings.sql",
    "run-calls.sql",
    "run-outputs.sql",
)
MISSING_DATABASE_URL = "DATABASE_URL이 없습니다."

Connect = Callable[[str], Awaitable[Any]]


def _rank(name: str) -> tuple[int, str]:
    return (PRIORITY.index(name) if name in PRIORITY else 100, name)


def schema_files(schema_dir: Path = SCHEMA_DIR) -> list[Path]:
    files = [path for path in schema_dir.iterdir() if path.is_file() and path.name.endswith(".sql")]
    return sorted(files, key=lambda path: _rank(path.name))


async def _asyncpg_connect(dsn: str) -> Any:
    import asyncpg

    return await asyncpg.connect(dsn)


async def apply_schema(
    database_url: str,
    files: Sequence[Path],
    *,
    out: TextIO,
    connect: Connect = _asyncpg_connect,
) -> list[str]:
    conn = await connect(to_asyncpg_dsn(database_url))
    applied: list[str] = []
    try:
        for path in files:
            await conn.execute(path.read_text(encoding="utf-8"))
            applied.append(path.name)
            print(f"  적용 {path.name}", file=out, flush=True)
    finally:
        await conn.close()
    return applied

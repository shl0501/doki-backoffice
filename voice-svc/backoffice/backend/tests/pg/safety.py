"""Safety rules for the opt-in PostgreSQL integration tests.

Ported from ``backoffice/backend/tests/pg-voices.integration.test.mjs``: the URL must be a local
(localhost/127.0.0.1) PostgreSQL URL with an explicit port, and BOTH the database name and the user
name must look disposable (``voice_backoffice_test_*``). The tests truncate every table.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

OPT_IN = "VOICE_BACKOFFICE_TEST_DATABASE_URL"
DATABASE_NAME = re.compile(r"voice_backoffice_test_[a-z0-9_]+")
OWNER_NAME = re.compile(r"voice_backoffice_test_[a-z0-9_]+")


@dataclass(frozen=True)
class PgTestTarget:
    url: str = field(repr=False)
    database: str
    owner: str


def parse_pg_test_url(raw: str) -> PgTestTarget:
    """Validate the opt-in URL. Error messages never contain the URL itself."""

    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ValueError(f"{OPT_IN} must be a valid PostgreSQL URL") from None
    if not parts.scheme or not parts.netloc:
        raise ValueError(f"{OPT_IN} must be a valid PostgreSQL URL")
    if parts.scheme not in {"postgres", "postgresql"}:
        raise ValueError(f"{OPT_IN} must use the postgres protocol")
    if parts.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError(f"{OPT_IN} must target localhost")
    if not port:
        raise ValueError(f"{OPT_IN} must use an explicit disposable port")
    database = unquote(parts.path[1:])
    owner = unquote(parts.username or "")
    if DATABASE_NAME.fullmatch(database) is None:
        raise ValueError(f"{OPT_IN} database must match {DATABASE_NAME.pattern}")
    if OWNER_NAME.fullmatch(owner) is None:
        raise ValueError(f"{OPT_IN} owner must match {OWNER_NAME.pattern}")
    return PgTestTarget(url=raw, database=database, owner=owner)

"""The opt-in rules for PostgreSQL integration tests (always runs; no database)."""

import pytest

from tests.pg.safety import OPT_IN, parse_pg_test_url

OWNER = "voice_backoffice_test_owner"
DB = "voice_backoffice_test_x"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not-a-url", "valid PostgreSQL URL"),
        (f"mysql://{OWNER}:pw@127.0.0.1:5434/{DB}", "postgres protocol"),
        (f"postgres://{OWNER}:pw@example.com:5432/{DB}", "must target localhost"),
        (f"postgres://{OWNER}:pw@127.0.0.1:5432/production", "database must match"),
        (f"postgres://postgres:pw@127.0.0.1:5432/{DB}", "owner must match"),
        (f"postgres://{OWNER}:pw@127.0.0.1/{DB}", "explicit disposable port"),
    ],
)
def test_opt_in_rejects_malformed_remote_or_non_disposable_targets(raw: str, message: str) -> None:
    with pytest.raises(ValueError) as raised:
        parse_pg_test_url(raw)
    assert message in str(raised.value)
    assert str(raised.value).startswith(OPT_IN)
    assert "pw@" not in str(raised.value)


def test_opt_in_accepts_a_local_disposable_database() -> None:
    target = parse_pg_test_url(f"postgresql://{OWNER}:secret-pw@localhost:5434/{DB}")
    assert (target.database, target.owner) == (DB, OWNER)
    assert "secret-pw" not in repr(target)

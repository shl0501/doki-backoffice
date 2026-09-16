import logging
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection

from app.api import auth as auth_module
from app.api.auth import INVALID_OR_MISSING_TOKEN, INVALID_TOKEN, Auth
from app.main import AUTH_DISABLED_WARNING
from tests.conftest import AUTH_HEADER, TOKEN, build_app


def connection(headers: dict[str, str] | None = None, query: bytes = b"") -> HTTPConnection:
    return HTTPConnection(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/objects",
            "headers": [
                (name.lower().encode("latin-1"), value.encode("latin-1"))
                for name, value in (headers or {}).items()
            ],
            "query_string": query,
        }
    )


# --- the check itself ---------------------------------------------------------------------------


def test_valid_bearer_token_passes() -> None:
    assert Auth(TOKEN).check_request(connection(AUTH_HEADER)) is None


@pytest.mark.parametrize(
    "header",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"bearer {TOKEN}"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer"},
        {"Authorization": TOKEN},
    ],
)
def test_invalid_or_missing_bearer_token_is_denied(header: dict[str, str]) -> None:
    assert Auth(TOKEN).check_request(connection(header)) == INVALID_OR_MISSING_TOKEN


def test_only_the_second_space_separated_segment_is_compared() -> None:
    # Legacy auth.mjs did `header.split(" ")` and took [scheme, value].
    header = {"Authorization": f"Bearer {TOKEN} trailing"}
    assert Auth(TOKEN).check_request(connection(header)) is None


@pytest.mark.parametrize("token", [None, ""])
def test_auth_is_disabled_without_a_configured_token(token: str | None) -> None:
    auth = Auth(token)
    assert auth.enabled is False
    assert auth.check_request(connection()) is None
    assert auth.check_token(None) is None
    assert auth.check_request_or_query_token(connection()) is None


def test_check_token_compares_a_raw_value() -> None:
    auth = Auth(TOKEN)
    assert auth.check_token(TOKEN) is None
    assert auth.check_token("wrong") == INVALID_TOKEN
    assert auth.check_token(None) == INVALID_TOKEN


def test_header_or_query_token_needs_only_one_to_pass() -> None:
    auth = Auth(TOKEN)
    assert auth.check_request_or_query_token(connection(AUTH_HEADER)) is None
    assert auth.check_request_or_query_token(connection(query=f"token={TOKEN}".encode())) is None
    denied = auth.check_request_or_query_token(
        connection({"Authorization": "Bearer wrong"}, query=b"token=wrong")
    )
    assert denied == INVALID_OR_MISSING_TOKEN


def test_query_token_uses_the_first_occurrence() -> None:
    auth = Auth(TOKEN)
    first_valid = connection(query=f"token={TOKEN}&token=wrong".encode())
    first_wrong = connection(query=f"token=wrong&token={TOKEN}".encode())
    assert auth.check_request_or_query_token(first_valid) is None
    assert auth.check_request_or_query_token(first_wrong) == INVALID_OR_MISSING_TOKEN


def test_comparison_is_timing_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bytes, bytes]] = []
    real_compare = auth_module.hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        calls.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr(auth_module.hmac, "compare_digest", spy)
    Auth(TOKEN).check_request(connection(AUTH_HEADER))
    Auth(TOKEN).check_token("wrong")
    assert len(calls) == 2


# --- the gate over HTTP -------------------------------------------------------------------------


def test_protected_path_without_token_is_401(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get("/api/v1/runs")
    assert response.status_code == 401
    assert response.json() == {"error": INVALID_OR_MISSING_TOKEN}


def test_protected_path_with_wrong_token_is_401(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get("/api/v1/runs", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401
    assert response.json() == {"error": INVALID_OR_MISSING_TOKEN}


def test_valid_token_passes_the_gate(make_client: Callable[..., TestClient]) -> None:
    # Past the gate, an unknown path lands on the router's 404.
    response = make_client().get("/api/v1/unknown", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": "not found"}


def test_gate_is_open_when_auth_is_disabled(make_client: Callable[..., TestClient]) -> None:
    response = make_client(api_token=None).get("/api/v1/unknown")
    assert response.status_code == 404
    assert response.json() == {"error": "not found"}


def test_objects_path_accepts_the_query_token(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    passed = client.get(f"/api/v1/objects?key=a.mp3&token={TOKEN}")
    denied = client.get("/api/v1/objects?key=a.mp3&token=wrong")
    # Gate passed: the objects route answers, and this app has no object store wired (501).
    assert passed.status_code == 501
    assert denied.status_code == 401
    assert denied.json() == {"error": INVALID_OR_MISSING_TOKEN}


def test_query_token_is_not_accepted_on_other_paths(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    assert client.get(f"/api/v1/runs?token={TOKEN}").status_code == 401
    assert client.post(f"/api/v1/objects?token={TOKEN}").status_code == 401


def test_startup_warns_loudly_when_auth_is_disabled(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.main"):
        with TestClient(build_app(api_token=None)):
            pass
    # Only this module's own warnings: app.clients.components warns separately about the
    # outbound clients it could not configure (tests/test_clients_components.py covers those).
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and record.name == "app.main"
    ]
    assert warnings == [AUTH_DISABLED_WARNING]


def test_startup_does_not_warn_when_auth_is_enabled(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.main"):
        with TestClient(build_app()):
            pass
    assert [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and record.name == "app.main"
    ] == []
    assert TOKEN not in caplog.text

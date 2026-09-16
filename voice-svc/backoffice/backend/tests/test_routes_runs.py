"""``/runs`` routes: wrappers, query parsing, the documented errors and the wire shapes.

The frontend bindings these cover are ``listRuns``, ``getRun``, ``getBlind``, ``getAnswerKey``,
``getScores`` and ``saveEvaluation`` in ``backoffice/frontend/src/api/runCatalog.js``, plus the
product API's inbound ``PUT /runs/:id/studio-session``.
"""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.routes.runs import ANSWER_KEY_WARNING, ROWS_REQUIRED, SUMMARY_REQUIRED
from tests.conftest import ALLOWED_ORIGIN, AUTH_HEADER
from tests.route_fakes import RUN_ID, CallLog, Stub, route_client

RUNS = "/api/v1/runs"
STARTED_AT = dt.datetime(2026, 8, 9, 21, 12, 9, 123456, tzinfo=dt.UTC)

DEFAULTS: dict[str, Any] = {
    "list_runs": [{"id": RUN_ID, "kind": "batch_ab"}],
    "get_run": {"id": RUN_ID, "kind": "batch_ab", "started_at": STARTED_AT},
    "get_lines": [{"line_index": 0, "text": "안녕", "cues": ["calm"]}],
    "get_blind": [{"repetition": 1, "letter": "A", "line_index": 0, "object_key": None}],
    "get_answer_key": [{"repetition": 1, "A": "routed", "B": "baseline"}],
    "get_scores": {"speaker": [{"clip_id": "A-01-001", "cosine": 0.7241}], "prosody": []},
    "save_evaluations": None,
    "save_studio_session": {"run_id": RUN_ID, "saved": True},
}


def runs_client(**overrides: Any) -> tuple[TestClient, CallLog]:
    log = CallLog()
    return route_client(runs=Stub(log, "runs", **{**DEFAULTS, **overrides})), log


# ── list ─────────────────────────────────────────────────────────────────────


def test_list_runs_wraps_and_defaults_the_limit() -> None:
    client, log = runs_client()
    response = client.get(RUNS, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json() == {"runs": [{"id": RUN_ID, "kind": "batch_ab"}]}
    assert log.calls[0].kwargs == {"kind": None, "limit": 50}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("?kind=batch_ab&limit=5", {"kind": "batch_ab", "limit": 5}),
        ("?limit=abc", {"kind": None, "limit": 50}),  # Number("abc") is NaN -> 50
        ("?limit=0", {"kind": None, "limit": 50}),  # 0 is falsy -> 50
        ("?limit=+%202+%20", {"kind": None, "limit": 2}),  # Number(" 2 ") === 2
        ("?kind=", {"kind": "", "limit": 50}),  # empty kind stays empty (no filter)
        ("?kind=realtime&kind=batch_ab", {"kind": "realtime", "limit": 50}),  # first wins
    ],
)
def test_list_runs_parses_the_query_like_urlsearchparams(
    query: str, expected: dict[str, Any]
) -> None:
    client, log = runs_client()
    assert client.get(f"{RUNS}{query}", headers=AUTH_HEADER).status_code == 200
    assert log.calls[0].kwargs == expected


# ── one run ──────────────────────────────────────────────────────────────────


def test_get_run_returns_run_and_lines() -> None:
    client, log = runs_client()
    body = client.get(f"{RUNS}/{RUN_ID}", headers=AUTH_HEADER).json()

    assert body["lines"] == [{"line_index": 0, "text": "안녕", "cues": ["calm"]}]
    assert body["run"]["id"] == RUN_ID
    assert log.names == ["runs.get_run", "runs.get_lines"]


def test_missing_run_is_404_and_does_not_read_lines() -> None:
    client, log = runs_client(get_run=None)
    response = client.get(f"{RUNS}/{RUN_ID}", headers=AUTH_HEADER)

    assert response.status_code == 404
    assert response.json() == {"error": "run not found"}
    assert log.names == ["runs.get_run"]


@pytest.mark.parametrize("path", ["한글런", "run%20id", "run.id", "run/extra"])
def test_a_run_id_outside_the_legacy_pattern_never_reaches_the_repository(path: str) -> None:
    client, log = runs_client()
    response = client.get(f"{RUNS}/{path}", headers=AUTH_HEADER)

    # "not found", not "run not found": the legacy route did not match at all.
    assert response.status_code == 404
    assert response.json() == {"error": "not found"}
    assert log.calls == []


# ── blind, answer key, scores ────────────────────────────────────────────────


def test_blind_is_wrapped_in_clips() -> None:
    client, _ = runs_client()
    body = client.get(f"{RUNS}/{RUN_ID}/blind", headers=AUTH_HEADER).json()
    assert body == {"clips": DEFAULTS["get_blind"]}
    assert "condition" not in body["clips"][0]


def test_answer_key_carries_the_warning() -> None:
    client, _ = runs_client()
    body = client.get(f"{RUNS}/{RUN_ID}/answer-key", headers=AUTH_HEADER).json()
    assert body == {"mappings": DEFAULTS["get_answer_key"], "warning": ANSWER_KEY_WARNING}


def test_an_empty_answer_key_is_404() -> None:
    client, _ = runs_client(get_answer_key=[])
    response = client.get(f"{RUNS}/{RUN_ID}/answer-key", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": "answer key not found"}


def test_scores_are_the_only_unwrapped_response() -> None:
    client, _ = runs_client()
    body = client.get(f"{RUNS}/{RUN_ID}/scores", headers=AUTH_HEADER).json()
    assert body == DEFAULTS["get_scores"]
    assert "scores" not in body


# ── evaluation ───────────────────────────────────────────────────────────────


def test_evaluation_saves_rows_and_reports_the_count() -> None:
    client, log = runs_client()
    rows = [{"repetition": 1, "letter": "A", "criterion": "same_person", "score": 4}]
    response = client.post(f"{RUNS}/{RUN_ID}/evaluation", json={"rows": rows}, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json() == {"saved": 1}
    assert log.args("runs.save_evaluations") == (RUN_ID, rows)


@pytest.mark.parametrize("body", [{"rows": []}, {"rows": "A"}, {}, {"rows": None}])
def test_evaluation_without_rows_is_400(body: dict[str, Any]) -> None:
    client, log = runs_client()
    response = client.post(f"{RUNS}/{RUN_ID}/evaluation", json=body, headers=AUTH_HEADER)

    assert response.status_code == 400
    assert response.json() == {"error": ROWS_REQUIRED}
    assert log.calls == []


def test_evaluation_with_an_empty_body_is_400() -> None:
    client, _ = runs_client()
    response = client.post(f"{RUNS}/{RUN_ID}/evaluation", headers=AUTH_HEADER)
    assert response.status_code == 400
    assert response.json() == {"error": ROWS_REQUIRED}


# ── studio session (inbound from the product API) ────────────────────────────


def test_studio_session_hands_the_summary_to_the_repository() -> None:
    client, log = runs_client()
    summary = {"status": "ready", "routing": {"voice_id": "v"}}
    response = client.put(
        f"{RUNS}/{RUN_ID}/studio-session", json={"summary": summary}, headers=AUTH_HEADER
    )

    assert response.status_code == 200
    assert response.json() == {"run_id": RUN_ID, "saved": True}
    assert log.args("runs.save_studio_session") == (RUN_ID, summary)


@pytest.mark.parametrize("body", [{}, {"summary": None}, {"summary": {}}])
def test_studio_session_without_a_summary_is_400(body: dict[str, Any]) -> None:
    client, log = runs_client()
    response = client.put(f"{RUNS}/{RUN_ID}/studio-session", json=body, headers=AUTH_HEADER)

    assert response.status_code == 400
    assert response.json() == {"error": SUMMARY_REQUIRED}
    assert log.calls == []


# ── gate, CORS and the wire format ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", RUNS),
        ("get", f"{RUNS}/{RUN_ID}"),
        ("get", f"{RUNS}/{RUN_ID}/blind"),
        ("get", f"{RUNS}/{RUN_ID}/answer-key"),
        ("get", f"{RUNS}/{RUN_ID}/scores"),
        ("post", f"{RUNS}/{RUN_ID}/evaluation"),
        ("put", f"{RUNS}/{RUN_ID}/studio-session"),
    ],
)
def test_every_run_route_is_behind_the_token(method: str, path: str) -> None:
    client, log = runs_client()
    response = getattr(client, method)(path)
    assert response.status_code == 401
    assert log.calls == []


def test_a_real_route_carries_cors_headers_and_the_legacy_content_type() -> None:
    client, _ = runs_client()
    response = client.get(RUNS, headers={**AUTH_HEADER, "Origin": ALLOWED_ORIGIN})
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert response.headers["content-type"] == "application/json; charset=utf-8"


def test_timestamps_leave_as_javascript_iso_strings() -> None:
    """node-postgres gave the legacy routes a Date; ``JSON.stringify`` wrote milliseconds + Z."""

    client, _ = runs_client()
    body = client.get(f"{RUNS}/{RUN_ID}", headers=AUTH_HEADER).json()
    assert body["run"]["started_at"] == "2026-08-09T21:12:09.123Z"


def test_non_utc_timestamps_are_converted_not_relabelled() -> None:
    seoul = dt.timezone(dt.timedelta(hours=9))
    client, _ = runs_client(
        get_run={"id": RUN_ID, "started_at": dt.datetime(2026, 8, 10, 6, 12, 9, tzinfo=seoul)}
    )
    body = client.get(f"{RUNS}/{RUN_ID}", headers=AUTH_HEADER).json()
    assert body["run"]["started_at"] == "2026-08-09T21:12:09.000Z"

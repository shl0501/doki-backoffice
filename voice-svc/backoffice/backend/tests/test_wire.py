"""The wire format: JS-shaped JSON, ``Number()`` query parsing and the body reader.

Task 2's repositories return what asyncpg decodes (``datetime``, ``int``), where node-postgres
gave the legacy routes a JS ``Date``. These pin the conversion the frontend and the product API
were written against.
"""

import datetime as dt
import decimal
import json
import uuid
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.testclient import TestClient

from app.api.wire import (
    BODY_TOO_LARGE,
    INVALID_JSON,
    MAX_BODY_BYTES,
    js_iso,
    js_json_default,
    js_limit,
    js_response,
    read_body,
)
from tests.conftest import AUTH_HEADER
from tests.route_fakes import JOB_ID, CallLog, Stub, route_client

UTC_NOON = dt.datetime(2026, 8, 9, 21, 12, 9, 123456, tzinfo=dt.UTC)


# ── timestamps ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (UTC_NOON, "2026-08-09T21:12:09.123Z"),
        (dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC), "2026-01-02T03:04:05.000Z"),
        # Microseconds are truncated, not rounded: node-postgres parsed milliseconds.
        (dt.datetime(2026, 1, 1, 0, 0, 0, 999999, tzinfo=dt.UTC), "2026-01-01T00:00:00.999Z"),
        (
            dt.datetime(2026, 8, 10, 6, 12, 9, tzinfo=dt.timezone(dt.timedelta(hours=9))),
            "2026-08-09T21:12:09.000Z",
        ),
        # A naive timestamp is read as UTC, like a `timestamptz` column with the server in UTC.
        (dt.datetime(2026, 8, 9, 21, 12, 9), "2026-08-09T21:12:09.000Z"),
    ],
)
def test_js_iso_matches_date_prototype_to_iso_string(value: dt.datetime, expected: str) -> None:
    assert js_iso(value) == expected


def test_json_default_covers_the_types_the_repositories_hand_back() -> None:
    assert js_json_default(dt.date(2026, 8, 9)) == "2026-08-09"
    assert js_json_default(uuid.UUID(int=1)) == "00000000-0000-0000-0000-000000000001"
    # node-postgres left numeric/bigint as text rather than lose precision.
    assert js_json_default(decimal.Decimal("0.7241")) == "0.7241"


@pytest.mark.parametrize("value", [b"bytes", {1, 2}, dt.timedelta(seconds=1), object()])
def test_json_default_refuses_values_with_no_contract_form(value: Any) -> None:
    with pytest.raises(TypeError):
        js_json_default(value)


# ── response body ────────────────────────────────────────────────────────────


def test_response_is_compact_utf8_json_with_the_legacy_content_type() -> None:
    response = js_response({"note": "한글", "at": UTC_NOON, "n": [1, None, True]})
    body = response.body.decode("utf-8")

    assert body == '{"note":"한글","at":"2026-08-09T21:12:09.123Z","n":[1,null,true]}'
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.headers["content-length"] == str(len(body.encode("utf-8")))


def test_a_job_row_serializes_exactly_as_json_stringify_would() -> None:
    log = CallLog()
    row = {
        "id": JOB_ID,
        "status": "queued",
        "cancel_requested": False,
        "flags": {"resume": None, "auto_select": True},
        "snapshot": {"state": {"budget": {"tts_calls": 3}}},
        "note": None,
        "created_at": UTC_NOON,
        "finished_at": None,
    }
    client = route_client(generation_jobs=Stub(log, "jobs", get_job=row))
    text = client.get(f"/api/v1/generation-jobs/{JOB_ID}", headers=AUTH_HEADER).text

    assert json.loads(text)["job"] == {
        **row,
        "created_at": "2026-08-09T21:12:09.123Z",
    }
    assert " " not in text.replace(" ", "")  # compact, like JSON.stringify


# ── query values ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 50),  # missing parameter: Number(null) === 0 -> falsy
        ("", 50),
        ("0", 50),
        ("abc", 50),
        ("5", 5),
        (" 2 ", 2),  # Number(" 2 ") === 2
        ("0x1", 1),  # Number("0x1") === 1
        ("-3", -3),  # negative is truthy, and stays as given
        ("1e2", 100),
    ],
)
def test_js_limit_follows_number_or_default(raw: Any, expected: int) -> None:
    assert js_limit(raw) == expected


# ── request body ─────────────────────────────────────────────────────────────


def body_client() -> TestClient:
    def add_probe(app: FastAPI) -> None:
        router = APIRouter()

        @router.post("/api/v1/_probe/body")
        async def echo(request: Request) -> Response:
            return js_response({"body": await read_body(request)})

        app.include_router(router)

    client = route_client()
    add_probe(client.app)  # type: ignore[arg-type]
    return client


def test_an_empty_body_reads_as_an_empty_object() -> None:
    response = body_client().post("/api/v1/_probe/body", headers=AUTH_HEADER)
    assert response.json() == {"body": {}}


def test_a_json_body_is_parsed_as_given() -> None:
    payload = {"rows": [1, 2], "note": "한글"}
    response = body_client().post("/api/v1/_probe/body", json=payload, headers=AUTH_HEADER)
    assert response.json() == {"body": payload}


def test_a_malformed_body_is_400() -> None:
    response = body_client().post(
        "/api/v1/_probe/body",
        content=b"{not json",
        headers={**AUTH_HEADER, "content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {"error": INVALID_JSON}


def test_a_body_over_a_mebibyte_is_refused() -> None:
    oversized = b'{"x":"' + b"a" * MAX_BODY_BYTES + b'"}'
    response = body_client().post(
        "/api/v1/_probe/body",
        content=oversized,
        headers={**AUTH_HEADER, "content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json() == {"error": BODY_TOO_LARGE}

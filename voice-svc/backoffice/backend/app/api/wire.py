"""The wire format of contract v1: JSON bodies, request bodies and query values, JS-shaped.

Task 2's repositories hand back the Python types asyncpg decodes (``datetime``, ``int``), where
node-postgres handed the legacy routes JS values (a ``Date``, a string for ``bigint``). The
callers — ``backoffice/frontend`` and the product API — were written against
``JSON.stringify`` of those, so the HTTP layer converts here instead of in the repositories:

- ``timestamptz`` -> ``Date.prototype.toISOString()``: UTC, milliseconds, ``Z``
  (``"2026-08-09T21:12:09.000Z"``), which is what ``fmtDate`` in the views slices;
- ``numeric`` and ``bigint`` -> the string node-postgres produced (no such column reaches this
  face today: ``run_calls.bytes`` and ``run_outputs.bytes`` were only ever read by
  ``GET /runs/:id/export`` and the call/output writes, none of which are ported);
- ``uuid`` -> text, already done by ``app.db.session``.

Routes therefore return a :class:`Response` built here rather than a dict: FastAPI's own
``jsonable_encoder`` would render a ``datetime`` as ``"2026-08-09T21:12:09+00:00"``.
"""

import datetime as dt
import decimal
import json
import math
import uuid
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from app.api.errors import ApiError
from app.domain.voice._js import to_number

JSON_MEDIA_TYPE = "application/json; charset=utf-8"
# readBody in http/v1/respond.mjs.
MAX_BODY_BYTES = 1024 * 1024
BODY_TOO_LARGE = "요청 본문이 너무 큽니다."
INVALID_JSON = "요청 본문이 올바른 JSON이 아닙니다."
DEFAULT_LIMIT = 50


def js_iso(value: dt.datetime) -> str:
    """``JSON.stringify(new Date(...))``: UTC with milliseconds, truncated like node-postgres."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    utc = value.astimezone(dt.UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def js_json_default(value: Any) -> Any:
    """Types ``json`` cannot encode, rendered as node-postgres + ``JSON.stringify`` did."""

    if isinstance(value, dt.datetime):
        return js_iso(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, decimal.Decimal):
        # node-postgres left numeric/bigint as text rather than lose precision.
        return str(value)
    if isinstance(value, dt.timedelta | bytes | set | frozenset):
        raise TypeError(f"{type(value).__name__} has no contract v1 JSON form")
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


class JsJsonResponse(JSONResponse):
    """``sendJson``: compact UTF-8 JSON with the legacy content type and content-length."""

    media_type = JSON_MEDIA_TYPE

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            default=js_json_default,
        ).encode("utf-8")


def js_response(
    payload: Any,
    status: int = HTTPStatus.OK,
    *,
    headers: Mapping[str, str] | None = None,
) -> JsJsonResponse:
    return JsJsonResponse(payload, status_code=status, headers=dict(headers or {}))


def first_query(request: Request, name: str) -> str | None:
    """``URLSearchParams.get``: the FIRST occurrence (Starlette's ``.get`` returns the last)."""

    values = request.query_params.getlist(name)
    return values[0] if values else None


def js_limit(raw: Any, default: int = DEFAULT_LIMIT) -> int | float:
    """``Number(raw) || 50`` — a non-number, an empty value and 0 all fall back to the default."""

    number = to_number(raw)
    if math.isnan(number) or number == 0:
        return default
    return number


async def read_body(request: Request) -> Any:
    """``readBody``: an empty body is ``{}``; over 1 MiB or malformed JSON is refused.

    Behavior change: the legacy helper threw plain errors, so both cases left as a 500. They are
    413 and 400 now, with the same operator-facing sentence for the size limit.
    """

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise ApiError(int(HTTPStatus.REQUEST_ENTITY_TOO_LARGE), BODY_TOO_LARGE)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise ApiError(int(HTTPStatus.BAD_REQUEST), INVALID_JSON) from error

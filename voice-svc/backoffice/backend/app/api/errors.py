"""Unified error wire format: every failure is an HTTP status plus ``{"error": "<message>"}``.

The frontend (``backoffice/frontend/src/api/client.js``) reads ``body.error`` as a string, so no
other shape leaves this service. The legacy thrown-error body ``{name, message, status}``
(``serializeError``) is intentionally not ported.
"""

import logging
import traceback
from collections.abc import Iterable, Mapping, Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

NOT_FOUND = "not found"
INTERNAL_ERROR = "internal server error"
INVALID_REQUEST = "요청 값이 올바르지 않습니다."
REDACTED = "[REDACTED]"


class JsonResponse(JSONResponse):
    media_type = "application/json; charset=utf-8"


class ApiError(Exception):
    """An expected failure answered with ``status`` and ``{"error": message}``."""

    # Port of `httpError(status, message)`, which built a plain JS Error; the Task 0 goldens
    # compare `error.name`. Never serialized — the body carries only the message.
    name = "Error"

    def __init__(self, status: int, message: str) -> None:
        if type(status) is not int or not 400 <= status <= 599:
            raise ValueError("ApiError status must be an HTTP error status (400-599)")
        super().__init__(message)
        self.status = status
        self.message = message


def error_response(
    status: int,
    message: str,
    *,
    headers: Mapping[str, str] | None = None,
    **extra: Any,
) -> JsonResponse:
    return JsonResponse({"error": message, **extra}, status_code=status, headers=headers)


def redact_secrets(text: object, secrets: Iterable[str]) -> str:
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, REDACTED)
    return result


def log_unexpected_error(
    method: str, path: str, error: BaseException, secrets: Iterable[str]
) -> None:
    """Log the traceback server-side with configured secret values redacted.

    ``path`` excludes the query string, which may carry ``?token=``.
    """

    detail = "".join(traceback.format_exception(error))
    logger.error("unhandled error on %s %s\n%s", method, path, redact_secrets(detail, secrets))


def describe_validation_errors(errors: Sequence[Any]) -> str:
    """Human-readable message from the first validation error, without echoing input values."""

    for item in errors:
        if not isinstance(item, Mapping):
            continue
        location = ".".join(str(part) for part in item.get("loc", ()))
        message = item.get("msg")
        if location and message:
            return f"요청 값이 올바르지 않습니다: {location} — {message}"
    return INVALID_REQUEST


async def api_error_handler(_request: Request, error: ApiError) -> JsonResponse:
    return error_response(error.status, error.message)


async def http_exception_handler(_request: Request, error: StarletteHTTPException) -> JsonResponse:
    # Router misses: the legacy router matched method and path together, so an unknown path and a
    # known path with the wrong method were both a plain 404 {"error": "not found"}.
    if error.status_code == HTTPStatus.METHOD_NOT_ALLOWED or (
        error.status_code == HTTPStatus.NOT_FOUND and error.detail == HTTPStatus.NOT_FOUND.phrase
    ):
        return error_response(HTTPStatus.NOT_FOUND, NOT_FOUND)
    if isinstance(error.detail, str) and error.detail:
        message = error.detail
    else:
        try:
            message = HTTPStatus(error.status_code).phrase
        except ValueError:
            message = "request failed"
    return error_response(error.status_code, message, headers=error.headers)


async def request_validation_error_handler(
    _request: Request, error: RequestValidationError
) -> JsonResponse:
    return error_response(HTTPStatus.BAD_REQUEST, describe_validation_errors(error.errors()))


def install_error_handlers(app: FastAPI, *, secrets: Sequence[str] = ()) -> None:
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)

    # Last resort for failures outside the request gate's own try/except (the gate normally turns
    # unhandled exceptions into this same body, with CORS headers attached).
    async def unexpected_error_handler(request: Request, error: Exception) -> JsonResponse:
        log_unexpected_error(request.method, request.url.path, error, secrets)
        return error_response(HTTPStatus.INTERNAL_SERVER_ERROR, INTERNAL_ERROR)

    app.add_exception_handler(Exception, unexpected_error_handler)

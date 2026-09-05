"""Stable, safe Admin API error wire format."""

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class AdminApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        retryable: bool,
        details: dict[str, Any],
        status_code: int,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details
        self.status_code = status_code


def error_payload(error: AdminApiError) -> dict[str, dict[str, Any]]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": error.details,
        }
    }


async def admin_api_error_handler(_request: Request, error: AdminApiError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content=error_payload(error))


__all__ = ["AdminApiError", "admin_api_error_handler", "error_payload"]

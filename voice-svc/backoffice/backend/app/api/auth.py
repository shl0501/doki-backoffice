"""API_TOKEN check (legacy ``http/auth.mjs``). With no token configured the check is disabled.

The request gate (``app.api.gate``) applies it; this module only decides.
"""

import hmac

from starlette.requests import HTTPConnection

INVALID_OR_MISSING_TOKEN = "invalid or missing token"
INVALID_TOKEN = "invalid token"


def _safe_equal(left: str | None, right: str | None) -> bool:
    return hmac.compare_digest((left or "").encode("utf-8"), (right or "").encode("utf-8"))


def _first_query_value(connection: HTTPConnection, name: str) -> str | None:
    # URLSearchParams.get() returns the first occurrence; Starlette's .get() returns the last.
    values = connection.query_params.getlist(name)
    return values[0] if values else None


class Auth:
    def __init__(self, token: str | None) -> None:
        self._token = token or None
        self.enabled = self._token is not None

    def check_request(self, connection: HTTPConnection) -> str | None:
        """``Authorization: Bearer <token>``. Returns None when allowed, else the denial reason."""

        if not self.enabled:
            return None
        parts = connection.headers.get("authorization", "").split(" ")
        scheme = parts[0]
        value = parts[1] if len(parts) > 1 else None
        if scheme != "Bearer" or not _safe_equal(value, self._token):
            return INVALID_OR_MISSING_TOKEN
        return None

    def check_token(self, value: str | None) -> str | None:
        """Compare one raw token value (the ``?token=`` query form). None when allowed."""

        if not self.enabled:
            return None
        if not _safe_equal(value, self._token):
            return INVALID_TOKEN
        return None

    def check_request_or_query_token(self, connection: HTTPConnection) -> str | None:
        """Header token or ``?token=``; denied only when both fail, with the header's reason.

        Only the audio GETs use this form (``paths.accepts_query_token`` — audio elements cannot
        send headers).
        """

        header_denied = self.check_request(connection)
        query_denied = self.check_token(_first_query_value(connection, "token"))
        if header_denied and query_denied:
            return header_denied
        return None

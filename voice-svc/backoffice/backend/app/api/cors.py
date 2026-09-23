"""CORS (legacy ``http/cors.mjs``): headers only for origins on the explicit allowlist."""

from collections.abc import Iterable

ALLOW_HEADERS = "authorization, content-type, idempotency-key"
ALLOW_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
MAX_AGE_SECONDS = "600"


class Cors:
    def __init__(self, allowed_origins: Iterable[str]) -> None:
        self._allowed = frozenset(allowed_origins)

    def allows(self, origin: str | None) -> bool:
        return origin is not None and origin in self._allowed

    def headers_for(self, origin: str | None) -> dict[str, str]:
        """Headers to add for this request's ``Origin``; empty when absent or not allowed."""

        if not origin or origin not in self._allowed:
            return {}
        return {
            "access-control-allow-origin": origin,
            "vary": "origin",
            "access-control-allow-headers": ALLOW_HEADERS,
            "access-control-allow-methods": ALLOW_METHODS,
            "access-control-max-age": MAX_AGE_SECONDS,
        }

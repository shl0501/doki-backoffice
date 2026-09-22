"""Request gate in front of every route: the legacy ``http/v1/routes.mjs`` preamble, in order.

1. Any ``OPTIONS`` request is a CORS preflight answered here with 204.
2. CORS headers go on every response for an allowed origin, error responses included.
3. Paths outside ``/api/v1/`` are 404 with an "API only" hint (no static files are served).
4. ``GET /api/v1/health`` stands in front of the auth gate.
5. ``GET /api/v1/objects`` and ``GET /api/v1/studio/assets/:id/content`` accept the header token
   or the ``?token=`` query token (``paths.accepts_query_token``).
6. Everything else needs ``Authorization: Bearer <API_TOKEN>``, so an unknown path is 401 before
   it can be 404.

WebSocket scopes pass straight through: the Studio relay (``app.services.studio_relay``) checks the
``Origin`` and the first-frame token itself, because a browser cannot put a header on a socket.

Unhandled exceptions become 500 ``{"error": "internal server error"}``. If the response has already
started, the connection is dropped instead of writing an error body over it.
"""

from collections.abc import Sequence
from http import HTTPStatus

from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.auth import Auth
from app.api.cors import Cors
from app.api.errors import INTERNAL_ERROR, NOT_FOUND, error_response, log_unexpected_error
from app.api.paths import API_ONLY_HINT, API_PREFIX, HEALTH_PATH, accepts_query_token


class ApiGateMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        cors: Cors,
        auth: Auth,
        secrets: Sequence[str] = (),
    ) -> None:
        self.app = app
        self.cors = cors
        self.auth = auth
        self.secrets = tuple(secrets)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        connection = HTTPConnection(scope)
        cors_headers = self.cors.headers_for(connection.headers.get("origin"))
        method: str = scope["method"]
        path: str = scope["path"]

        if method == "OPTIONS":
            await Response(status_code=HTTPStatus.NO_CONTENT, headers=cors_headers)(
                scope, receive, send
            )
            return

        if not path.startswith(f"{API_PREFIX}/"):
            response = error_response(
                HTTPStatus.NOT_FOUND, NOT_FOUND, headers=cors_headers, hint=API_ONLY_HINT
            )
            await response(scope, receive, send)
            return

        if not (method == "GET" and path == HEALTH_PATH):
            if accepts_query_token(method, path):
                denied = self.auth.check_request_or_query_token(connection)
            else:
                denied = self.auth.check_request(connection)
            if denied:
                response = error_response(HTTPStatus.UNAUTHORIZED, denied, headers=cors_headers)
                await response(scope, receive, send)
                return

        response_started = False

        async def send_with_cors(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                if cors_headers:
                    message.setdefault("headers", [])
                    headers = MutableHeaders(scope=message)
                    for name, value in cors_headers.items():
                        headers[name] = value
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_with_cors)
        except Exception as error:  # noqa: BLE001 - every failure must leave as {"error": ...}
            log_unexpected_error(method, path, error, self.secrets)
            if response_started:
                # Returning without completing the response makes the server drop the connection.
                return
            response = error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, INTERNAL_ERROR, headers=cors_headers
            )
            await response(scope, receive, send)

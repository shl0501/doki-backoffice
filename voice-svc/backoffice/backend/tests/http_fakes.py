"""Fake httpx transports for the outbound client tests. No socket is ever opened.

``FakeHttp`` answers each request from a scripted list: an ``httpx.Response``, an exception to
raise (connection failure, timeout), or a callable taking the request. Every request is recorded
with its body already read, so tests can assert on URL, method, headers and payload.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

Reply = httpx.Response | BaseException | Callable[[httpx.Request], httpx.Response]


def json_response(
    body: Any, status: int = 200, *, headers: dict[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json", **(headers or {})},
    )


def text_response(
    text: str,
    status: int = 200,
    *,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """A plain-text response; ``reason`` pins the status text the JS ``statusText`` recorded."""

    extensions = {"reason_phrase": reason.encode("ascii")} if reason is not None else {}
    return httpx.Response(
        status, content=text.encode("utf-8"), headers=headers or {}, extensions=extensions
    )


class FakeHttp:
    """Scripted transport plus the ``httpx.AsyncClient`` wired to it."""

    def __init__(self, *replies: Reply) -> None:
        self.replies: list[Reply] = list(replies)
        self.calls: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)
        self.client = httpx.AsyncClient(transport=self.transport)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        if not self.replies:
            raise AssertionError(f"unexpected extra request: {request.method} {request.url}")
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return reply(request)
        return reply

    @property
    def urls(self) -> list[str]:
        return [str(call.url) for call in self.calls]

    @property
    def methods(self) -> list[str]:
        return [call.method for call in self.calls]

    def body(self, index: int = 0) -> Any:
        return json.loads(self.calls[index].content.decode("utf-8"))

    async def aclose(self) -> None:
        await self.client.aclose()

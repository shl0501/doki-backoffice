"""Test doubles for the HTTP face: scripted repositories and services wired into a real app.

Same spirit as ``tests/fakes.py`` (storage) and ``tests/http_fakes.py`` (outbound HTTP) — nothing
here opens a socket or touches a database. :class:`Stub` records every call in order and answers
from a scripted value, a callable, or by raising, which is how the legacy ``node:test`` route
suites asserted call order and payloads too.

``route_client`` builds the real FastAPI app (gate, CORS, error handlers, routers) and puts the
fakes on ``app.state`` directly: a plain ``TestClient`` does not run the lifespan, so nothing
tries to assemble Postgres, S3 or outbound clients.
"""

from __future__ import annotations

import copy
import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import ALLOWED_ORIGIN, TOKEN, build_app

VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
BASELINE_ID = "bbbbbbbb-2222-4222-8222-222222222222"
MODEL_ID = "cccccccc-3333-4333-8333-333333333333"
PUBLICATION_ID = "dddddddd-4444-4444-8444-444444444444"
RUN_ID = "20260809-211209"
JOB_ID = "4f0c2b7a-9d31-4a55-8f10-2c6b0a1e77d3"


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]


@dataclass
class CallLog:
    calls: list[Call] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [call.name for call in self.calls]

    def args(self, name: str) -> tuple[Any, ...]:
        """Positional arguments of the first call to ``name``."""

        for call in self.calls:
            if call.name == name:
                return call.args
        raise AssertionError(f"{name} was not called: {self.names}")

    def called(self, name: str) -> bool:
        return name in self.names


class Stub:
    """A collaborator whose methods are scripted. ``Stub(log, "ledger", get_voice=...)``.

    A scripted value is returned (deep-copied), an exception is raised, and a callable is invoked
    with the same arguments (awaited when it returns an awaitable).
    """

    def __init__(self, log: CallLog, prefix: str, **methods: Any) -> None:
        self.__dict__["_log"] = log
        self.__dict__["_prefix"] = prefix
        self.__dict__["_methods"] = methods

    def script(self, **methods: Any) -> Stub:
        self._methods.update(methods)
        return self

    def __getattr__(self, name: str) -> Callable[..., Any]:
        methods = self.__dict__["_methods"]
        if name not in methods:
            raise AttributeError(name)
        log: CallLog = self.__dict__["_log"]
        label = f"{self.__dict__['_prefix']}.{name}" if self.__dict__["_prefix"] else name

        async def call(*args: Any, **kwargs: Any) -> Any:
            log.calls.append(Call(label, args, kwargs))
            value = methods[name]
            if isinstance(value, BaseException):
                raise value
            if callable(value):
                result = value(*args, **kwargs)
                return await result if inspect.isawaitable(result) else result
            return copy.deepcopy(value)

        return call


class FakeStoredObject:
    """What ``ObjectStore.open`` returns: metadata plus an async chunk iterator."""

    def __init__(
        self, chunks: Iterable[bytes], content_type: str, content_length: int | None
    ) -> None:
        self._chunks = list(chunks)
        self.content_type = content_type
        self.content_length = content_length
        self.closed = False

    @property
    def chunks(self) -> Any:
        async def iterate() -> Any:
            try:
                for chunk in self._chunks:
                    yield chunk
            finally:
                self.closed = True

        return iterate()


class FakeSpeech:
    """What the Fish client hands the audition route: an undrained stream it must close."""

    def __init__(self, *chunks: bytes, content_type: str = "audio/mpeg") -> None:
        self._chunks = list(chunks)
        self.content_type = content_type
        self.closed = False

    async def aiter_bytes(self, chunk_size: int | None = None) -> Any:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def route_app(
    *,
    runs: Any = None,
    generation_jobs: Any = None,
    voice_ledger: Any = None,
    objects: Any = None,
    emotion_scripts: Any = None,
    publisher: Any = None,
    audition: Any = None,
    voice_design: Any = None,
    voice_svc: Any = None,
    studio_connect: Any = None,
    api_token: str | None = TOKEN,
    allowed_origins: Iterable[str] = (ALLOWED_ORIGIN,),
) -> FastAPI:
    storage = SimpleNamespace(engine="pg")
    for name, value in (
        ("runs", runs),
        ("generation_jobs", generation_jobs),
        ("voice_ledger", voice_ledger),
        ("objects", objects),
        ("emotion_scripts", emotion_scripts),
    ):
        if value is not None:
            setattr(storage, name, value)
    app = build_app(api_token=api_token, allowed_origins=allowed_origins, storage=storage)
    app.state.catalog = storage
    app.state.publisher = publisher
    app.state.audition = audition
    app.state.voice_design = voice_design
    if voice_svc is not None:
        app.state.clients = SimpleNamespace(voice_svc=voice_svc)
    app.state.studio_connect = studio_connect
    return app


def route_client(**kwargs: Any) -> TestClient:
    return TestClient(route_app(**kwargs))

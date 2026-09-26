"""The components the routes read off ``app.state``, with the legacy "not wired" answers.

``bin/serve.mjs`` could start without a ledger, a publisher or an audition service, and the
router answered 501 for exactly the paths that needed them while the run catalog kept serving.
The Python service always assembles all of them at startup (storage refuses to start without a
database), so these 501s only appear in a partially wired app — which is what the tests build.
"""

from typing import Any

from fastapi import Request
from starlette.requests import HTTPConnection

from app.api.errors import ApiError

STORAGE_UNAVAILABLE = "저장 계층이 배선되지 않았습니다."
LEDGER_UNAVAILABLE = "Voice 원장이 배선되지 않았습니다."
PUBLISHER_UNAVAILABLE = "발행이 배선되지 않았습니다."
AUDITION_UNAVAILABLE = "후보 청취가 배선되지 않았습니다."
VOICE_SVC_UNAVAILABLE = "제품 API 클라이언트가 배선되지 않았습니다."
VOICE_DESIGN_UNAVAILABLE = "목소리 디자인이 배선되지 않았습니다."
EMOTION_SCRIPTS_UNAVAILABLE = "감정 대본 저장소가 배선되지 않았습니다."


def _required(value: Any, message: str) -> Any:
    if value is None:
        raise ApiError(501, message)
    return value


def storage(request: Request) -> Any:
    return _required(getattr(request.app.state, "storage", None), STORAGE_UNAVAILABLE)


def runs_repository(request: Request) -> Any:
    return _required(getattr(storage(request), "runs", None), STORAGE_UNAVAILABLE)


def generation_jobs_repository(request: Request) -> Any:
    return _required(getattr(storage(request), "generation_jobs", None), STORAGE_UNAVAILABLE)


def object_store(request: Request) -> Any:
    return _required(getattr(storage(request), "objects", None), STORAGE_UNAVAILABLE)


def emotion_scripts(request: Request) -> Any:
    return _required(
        getattr(storage(request), "emotion_scripts", None), EMOTION_SCRIPTS_UNAVAILABLE
    )


def voice_ledger(request: Request) -> Any:
    return _required(getattr(storage(request), "voice_ledger", None), LEDGER_UNAVAILABLE)


def optional_voice_ledger(request: Request) -> Any:
    """The ledger if one is wired, else ``None`` — the job enqueue check is skipped without it."""

    return getattr(getattr(request.app.state, "storage", None), "voice_ledger", None)


def publisher(request: Request) -> Any:
    return _required(getattr(request.app.state, "publisher", None), PUBLISHER_UNAVAILABLE)


def audition(request: Request) -> Any:
    return _required(getattr(request.app.state, "audition", None), AUDITION_UNAVAILABLE)


def voice_design(request: Request) -> Any:
    return _required(getattr(request.app.state, "voice_design", None), VOICE_DESIGN_UNAVAILABLE)


def voice_svc(connection: HTTPConnection) -> Any:
    """The product API client. Takes an ``HTTPConnection`` so the Studio socket can use it too."""

    clients = getattr(connection.app.state, "clients", None)
    return _required(getattr(clients, "voice_svc", None), VOICE_SVC_UNAVAILABLE)

"""Outbound client assembly: settings in, ready clients out, plus the boot lines.

Mirrors ``backoffice/backend/bin/serve.mjs``. An unconfigured client is **not** a startup failure
(the JS only printed a warning): it stays unavailable and the route it feeds answers exactly what
the JS answered — candidate audition without ``FISH_AUDIO_API_KEY`` is a 503, and the retire guard
without api-svc settings refuses to confirm character usage.

The storage layer is the opposite (``app.storage.components`` refuses to start without a database),
which is why the two assemblies stay apart.
"""

import logging
from dataclasses import dataclass
from typing import Any

from app.clients.api_svc import ApiSvcClient
from app.clients.voice_svc import VoiceSvcClient, resolve_base
from app.config import Settings
from app.media.ffmpeg import FfmpegClient, build_ffmpeg_client

logger = logging.getLogger(__name__)

FISH_KEY_PRESENT = (
    "Fish 키 있음 — 과금은 후보 청취(POST /voices/:id/audition)와 목소리 디자인"
    "(POST /voice-designs·/rounds·/clone) 두 면뿐입니다"
)
FISH_KEY_MISSING = "Fish 키 없음 — 후보 청취·목소리 디자인은 503 입니다 (FISH_AUDIO_API_KEY)"
VOICE_SVC_TOKEN_FALLBACK = (
    "VOICE_SVC_BACKOFFICE_TOKEN 이 없어 API_TOKEN 으로 제품 API 를 부릅니다 — "
    "토큰이 분리되면 publish 가 401 입니다."
)
API_SVC_MISSING = (
    "API_SVC_BASE_URL·API_SVC_ADMIN_TOKEN 이 없어 이 Voice 를 쓰는 캐릭터를 확인할 수 없습니다 — "
    "retire 는 거절됩니다."
)


def voice_svc_base(settings: Settings) -> str:
    """``VOICE_SVC_BASE || EMOTION_VOICE_SERVER || http://127.0.0.1:8787``."""

    return resolve_base(settings.voice_svc_base, settings.emotion_voice_server)


def voice_svc_token(settings: Settings) -> str | None:
    """``VOICE_SVC_BACKOFFICE_TOKEN || API_TOKEN`` — the product token is a superset."""

    return settings.voice_svc_backoffice_token_value or settings.api_token or None


def build_voice_svc_client(settings: Settings) -> VoiceSvcClient:
    return VoiceSvcClient(voice_svc_base(settings), voice_svc_token(settings))


def build_api_svc_client(settings: Settings) -> ApiSvcClient | None:
    """``None`` when unconfigured — the retire guard reads that as "cannot confirm"."""

    base_url, token = settings.api_svc_base_url, settings.api_svc_admin_token_value
    if not base_url or not token:
        return None
    return ApiSvcClient(base_url, token)


def build_openai_client(settings: Settings) -> Any | None:
    """An ``AsyncOpenAI`` when ``OPENAI_API_KEY`` is set, else ``None``. Imported lazily."""

    api_key = settings.openai_api_key_value
    if not api_key:
        return None
    from openai import AsyncOpenAI  # noqa: PLC0415 - only the OpenAI paths pay this import

    return AsyncOpenAI(api_key=api_key)


@dataclass
class Clients:
    """Everything this service calls outward. ``fish_api_key`` is passed per call, as in the JS."""

    voice_svc: VoiceSvcClient
    api_svc: ApiSvcClient | None = None
    fish_api_key: str | None = None
    openai_api_key: str | None = None
    # ffmpeg/ffprobe adapter. Always present: when the binaries are missing the probe reports
    # `{available: false, reason: "FFmpeg/FFprobe를 찾지 못했습니다."}`, exactly as the JS did,
    # instead of the measurement being silently skipped.
    media: FfmpegClient | None = None

    @property
    def probe(self) -> Any:
        """``FfmpegClient.probe_audio`` for ``app.clients.fish.request_audio``."""

        return None if self.media is None else self.media.probe_audio

    @property
    def fish_enabled(self) -> bool:
        return bool(self.fish_api_key)

    @property
    def api_svc_enabled(self) -> bool:
        return self.api_svc is not None

    async def close(self) -> None:
        await self.voice_svc.aclose()
        if self.api_svc is not None:
            await self.api_svc.aclose()


def build_clients(settings: Settings) -> Clients:
    """Assemble every outbound client. Missing settings disable a path, never startup."""

    return Clients(
        voice_svc=build_voice_svc_client(settings),
        api_svc=build_api_svc_client(settings),
        fish_api_key=settings.fish_audio_api_key_value,
        openai_api_key=settings.openai_api_key_value,
        media=build_ffmpeg_client(settings),
    )


def startup_lines(settings: Settings) -> list[tuple[int, str]]:
    """``(log level, message)`` for boot, in the order ``bin/serve.mjs`` printed them."""

    lines = [(logging.INFO, f"제품 API {voice_svc_base(settings)}")]
    lines.append(
        (logging.INFO, FISH_KEY_PRESENT)
        if settings.fish_audio_api_key_value
        else (logging.WARNING, FISH_KEY_MISSING)
    )
    if not settings.voice_svc_backoffice_token_value:
        lines.append((logging.WARNING, VOICE_SVC_TOKEN_FALLBACK))
    if not settings.has_api_svc_config:
        lines.append((logging.WARNING, API_SVC_MISSING))
    return lines


def log_startup(settings: Settings) -> None:
    for level, message in startup_lines(settings):
        logger.log(level, "%s", message)

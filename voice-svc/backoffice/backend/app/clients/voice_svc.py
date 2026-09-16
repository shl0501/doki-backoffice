"""One client for the product API (port 8787) — product face and backoffice face.

Merges the two legacy JS clients:

- ``voice-lab/lib/product-api.mjs`` — product face ``/api/v1``: ``GET /voices``,
  ``GET /voice-capabilities``, ``GET /tts/recipe``, ``POST /classify``, TTS asset content.
- ``backoffice/backend/adapters/voice-svc.mjs`` — backoffice face ``/api/v1/backoffice``:
  publish (with ``Idempotency-Key``), retire and the publication history the publish retry
  compares against, plus the 60-second recipe cache.

**Not ported (plan item (a)):** the audio deletion queue. The product API removed
``/api/v1/backoffice/operations/asset-deletions…``; those paths answer 404 now.

**One error shape.** The two JS files raised different errors for the same failure. The port
keeps the backoffice adapter's shape everywhere, because ``voice_publisher`` splits 4xx from 5xx
on ``upstream_status``:

- non-2xx → ``VoiceSvcError(status=502, upstream_status=<remote code>, upstream_body=<detail>)``
- connect failure or timeout → ``VoiceSvcError(status=502, upstream_status=None)``, cause attached

The product-face callers (evaluation) only showed ``error.message``, so they are unaffected
beyond the message text.
"""

import json
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from app.clients.errors import ClientError
from app.domain.voice._js import js_str

API_PREFIX = "/api/v1"
BACKOFFICE_PREFIX = "/api/v1/backoffice"

DEFAULT_BASE = "http://127.0.0.1:8787"
# adapters/voice-svc.mjs: 30s for the backoffice face and the recipe.
DEFAULT_TIMEOUT_SECONDS = 30.0
# lib/product-api.mjs: 120s for the product face (classification and asset downloads are slow).
DEFAULT_PRODUCT_TIMEOUT_SECONDS = 120.0
RECIPE_TTL_SECONDS = 60.0

# JS `encodeURIComponent` leaves these unescaped.
_URI_COMPONENT_SAFE = "-_.!~*'()"
_DETAIL_LIMIT = 500

_NO_BODY: Any = object()


class VoiceSvcError(ClientError):
    """The product API refused the call or could not be reached."""


def strip_trailing_slashes(base: Any) -> str:
    """``String(base).replace(/\\/+$/, "")`` — the JS root normalisation."""

    return js_str(base).rstrip("/")


def resolve_base(base: str | None = None, fallback: str | None = None) -> str:
    """``VOICE_SVC_BASE || EMOTION_VOICE_SERVER || 127.0.0.1:8787`` (empty counts as unset)."""

    return strip_trailing_slashes(base or fallback or DEFAULT_BASE)


def _detail(response: httpx.Response) -> str:
    """``body.error ?? body.message ?? JSON.stringify(body)``, else the text truncated to 500."""

    try:
        body = response.json()
    except ValueError:
        try:
            return response.text[:_DETAIL_LIMIT]
        except (UnicodeDecodeError, httpx.HTTPError):
            return ""
    if isinstance(body, Mapping):
        for key in ("error", "message"):
            value = body.get(key)
            if value is not None:
                return js_str(value)
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


class VoiceSvcClient:
    """Product API calls. One token opens both faces (the backoffice token is a superset)."""

    def __init__(
        self,
        base: str = DEFAULT_BASE,
        token: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        product_timeout: float = DEFAULT_PRODUCT_TIMEOUT_SECONDS,
        recipe_ttl_seconds: float = RECIPE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = strip_trailing_slashes(base)
        self._token = token or None
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout
        self._product_timeout = product_timeout
        self._recipe_ttl_seconds = recipe_ttl_seconds
        self._clock = clock
        self._recipe_cache: tuple[float, Any] | None = None

    @property
    def base(self) -> str:
        return self._base

    @property
    def classify_endpoint(self) -> str:
        return self._endpoint("/classify")

    def _endpoint(self, path: str) -> str:
        return f"{self._base}{API_PREFIX}{path}"

    def _backoffice(self, path: str) -> str:
        return f"{self._base}{BACKOFFICE_PREFIX}{path}"

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        headers.update(extra or {})
        return headers

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def _request(
        self,
        method: str,
        url: str,
        *,
        body: Any = _NO_BODY,
        extra_headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        headers = dict(extra_headers or {})
        content: bytes | None = None
        if body is not _NO_BODY:
            headers.setdefault("Content-Type", "application/json")
            content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            response = await self._http().request(
                method,
                url,
                headers=self._headers(headers),
                content=content,
                timeout=self._timeout if timeout is None else timeout,
            )
        except httpx.HTTPError as cause:
            # Connection failure or timeout — no upstream_status. The publisher reads that as
            # "retryable".
            raise VoiceSvcError(
                f"제품 API 에 닿지 못했습니다 ({url}): {cause}", status=502
            ) from cause
        if response.is_success:
            return response
        detail = _detail(response)
        raise VoiceSvcError(
            f"제품 API {response.status_code} ({url}): {detail}",
            status=502,
            upstream_status=response.status_code,
            upstream_body=detail,
        )

    async def _send_json(
        self,
        method: str,
        url: str,
        *,
        body: Any = _NO_BODY,
        extra_headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        response = await self._request(
            method, url, body=body, extra_headers=extra_headers, timeout=timeout
        )
        try:
            return response.json()
        except ValueError as cause:
            raise VoiceSvcError(
                f"제품 API 응답이 JSON 이 아닙니다 ({url}).",
                status=502,
                upstream_status=response.status_code,
            ) from cause

    # ----- product face -------------------------------------------------------------------

    async def voices(self) -> Any:
        """Voice sets, profiles and the cue allowlist. No paid call."""

        return await self._send_json(
            "GET", self._endpoint("/voices"), timeout=self._product_timeout
        )

    async def voice_capabilities(self) -> Any:
        return await self._send_json(
            "GET", self._endpoint("/voice-capabilities"), timeout=self._product_timeout
        )

    async def classify(self, body: Any) -> Any:
        """Script -> per-line voice and cues. One OpenAI call, billed to the product API."""

        return await self._send_json(
            "POST", self.classify_endpoint, body=body, timeout=self._product_timeout
        )

    async def audio_asset(self, asset_id: Any) -> bytes:
        path = f"/tts/assets/{quote(js_str(asset_id), safe=_URI_COMPONENT_SAFE)}/content"
        response = await self._request(
            "GET", self._endpoint(path), timeout=self._product_timeout
        )
        return response.content

    async def recipe(self) -> Any:
        """The Fish request recipe (product face, no paid call), cached for 60 seconds."""

        if self._recipe_cache is not None:
            cached_at, value = self._recipe_cache
            if self._clock() - cached_at < self._recipe_ttl_seconds:
                return value
        value = await self._send_json("GET", self._endpoint("/tts/recipe"))
        self._recipe_cache = (self._clock(), value)
        return value

    # ----- backoffice face ----------------------------------------------------------------

    async def publish(
        self, voice_id: Any, payload: Any, *, idempotency_key: Any = None
    ) -> Any:
        """``PUT …/voices/:id/publish`` — 201 a new version, 200 a replay. Both are success."""

        quoted = quote(js_str(voice_id), safe=_URI_COMPONENT_SAFE)
        headers = (
            {"Idempotency-Key": js_str(idempotency_key)} if idempotency_key is not None else {}
        )
        return await self._send_json(
            "PUT",
            self._backoffice(f"/voices/{quoted}/publish"),
            body=payload,
            extra_headers=headers,
        )

    async def retire(self, voice_id: Any) -> Any:
        quoted = quote(js_str(voice_id), safe=_URI_COMPONENT_SAFE)
        return await self._send_json(
            "POST", self._backoffice(f"/voices/{quoted}/retire"), body={}
        )

    async def published(self, voice_id: Any) -> Any:
        """Publication history. Publish retry matches ``versions[].source.publication_id``."""

        quoted = quote(js_str(voice_id), safe=_URI_COMPONENT_SAFE)
        return await self._send_json("GET", self._backoffice(f"/voices/{quoted}"))

"""Backoffice api-svc lookup: which characters use a Voice (the retire guard's input).

Contract (fixed with the api-svc owner, backoffice commit ``c9dae1b``):

    GET /api/v1/admin/voices/{voice_id}/characters
    Authorization: Bearer <admin JWT>        (api-svc `require_admin`)
    200 -> {"items": [{"id": int, "name": str|null, "handle": str|null}]}

- ``voice_id`` is a UUID; a malformed one is a 422 from api-svc.
- Every character whose ``voice_id`` matches is listed, active or not, ordered by id.
- A Voice nobody uses is an **empty list**, not a 404.
- ``name`` and ``handle`` are nullable columns. Display falls back name -> handle -> id
  (:attr:`VoiceCharacter.label`).

**Fail closed.** Only a well-formed 200 produces a list. Any other outcome — 401, 404, 5xx,
timeout, connection failure, unreadable body — raises :class:`VoiceUsageUnavailable`, so the
caller can never mistake "could not confirm" for "unused". The retire decision itself is Task 3.

Known limitation, accepted by the user (api-svc ADR-0018): nothing locks between this lookup and
the retire, so a character assigned in that window is not seen. The order "look up, then retire"
is the whole guarantee.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.clients.errors import ClientError

ADMIN_VOICE_CHARACTERS_PATH = "/api/v1/admin/voices/{voice_id}/characters"
DEFAULT_TIMEOUT_SECONDS = 3.0

NOT_CONFIGURED = (
    "api-svc 조회 설정이 없습니다 (API_SVC_BASE_URL·API_SVC_ADMIN_TOKEN) — "
    "이 Voice 를 쓰는 캐릭터를 확인할 수 없습니다."
)
UNREACHABLE = "api-svc 에 닿지 못해 이 Voice 를 쓰는 캐릭터를 확인할 수 없습니다"
REFUSED = "api-svc 가 이 Voice 를 쓰는 캐릭터를 확인해 주지 않았습니다"
UNREADABLE = "api-svc 응답을 이해할 수 없어 이 Voice 를 쓰는 캐릭터를 확인할 수 없습니다."

_URI_COMPONENT_SAFE = "-_.!~*'()"


class VoiceUsageUnavailable(ClientError):
    """Character usage could not be confirmed. The caller must refuse to retire."""


@dataclass(frozen=True)
class VoiceCharacter:
    """One character that uses the Voice. ``name`` and ``handle`` are nullable in api-svc."""

    id: int
    name: str | None = None
    handle: str | None = None

    @property
    def label(self) -> str:
        """Display fallback: name -> handle -> id."""

        return self.name or self.handle or str(self.id)


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise ValueError("name and handle must be a string or null")


def parse_characters(payload: Any) -> list[VoiceCharacter]:
    """``{"items": [...]}`` -> characters. Raises ``ValueError`` on anything unexpected."""

    if not isinstance(payload, Mapping):
        raise ValueError("response body must be an object")
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("items must be an array")
    characters = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("each item must be an object")
        identifier = item.get("id")
        if type(identifier) is not int:
            raise ValueError("item id must be an integer")
        characters.append(
            VoiceCharacter(
                id=identifier,
                name=_optional_text(item.get("name")),
                handle=_optional_text(item.get("handle")),
            )
        )
    return characters


class ApiSvcClient:
    """Admin-authenticated reader of the character ledger. Same env names as chat-svc."""

    def __init__(
        self,
        base_url: str,
        admin_token: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.base_url = str(base_url).rstrip("/")
        self._admin_token = admin_token
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def voice_characters(self, voice_id: Any) -> list[VoiceCharacter]:
        """Characters using ``voice_id``. Empty means unused; anything else raises."""

        quoted = quote(str(voice_id), safe=_URI_COMPONENT_SAFE)
        url = f"{self.base_url}{ADMIN_VOICE_CHARACTERS_PATH.format(voice_id=quoted)}"
        try:
            response = await self._http().get(
                url,
                headers={"Authorization": f"Bearer {self._admin_token}"},
                timeout=self._timeout,
            )
        except httpx.HTTPError as cause:
            raise VoiceUsageUnavailable(f"{UNREACHABLE}: {cause}", status=502) from cause
        if response.status_code != 200:
            raise VoiceUsageUnavailable(
                f"{REFUSED} ({response.status_code}).",
                status=502,
                upstream_status=response.status_code,
            )
        try:
            return parse_characters(response.json())
        except ValueError as cause:
            raise VoiceUsageUnavailable(
                UNREADABLE, status=502, upstream_status=response.status_code
            ) from cause

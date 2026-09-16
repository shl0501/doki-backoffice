"""publish · retry · retire — two-phase publication between the local ledger and the product API.

Port of ``backoffice/backend/services/voice-publisher.mjs``:

1. local txn: validate the draft, insert ``voice_publications`` ``pending`` with the payload
   (:meth:`VoiceLedgerRepository.begin_publication`);
2. remote, **outside** any transaction: ``PUT …/voices/:id/publish`` with
   ``Idempotency-Key = publication.id``;
3. local: 2xx -> ``complete_publication`` (version recorded, draft closed) · 4xx ->
   ``fail_publication`` (this publication is over, the draft stays open) · 5xx or a connection
   failure -> ``retryable_publication`` (still pending, a retry resends the same bytes).

Calling the remote first would leave the product holding a version this ledger never recorded;
calling it inside the transaction would hold row locks for the whole timeout. The one pending row
is at once "only one publication in flight", "the bytes that were sent" and "resumable".
Publish, retry and retire for one voice are serialized by the per-voice advisory lock
(:meth:`with_publication_lock`), which answers 409 on contention instead of waiting.

Two deliberate differences from the JS (both recorded in the parity inventory):

- **An unknown remote ``publication_status`` is no longer swallowed.** The JS raised its "unknown
  status" error inside the `try` that reconciles against the remote history, so its own `catch`
  turned it into the generic ``제품 API 에 닿지 못했습니다`` 502 — an operator could not tell a
  dead product API from one answering something this service does not understand. The status is
  now checked outside that `catch` and both the raised message and the recorded ``last_error``
  name it. The publication still stays ``pending`` (nothing is known about the remote state).
- **The retire guard** (plan item (c)): before retiring, api-svc is asked which characters use the
  Voice. Only a 200 with an empty list lets the retire through; characters in use are 409 with the
  list, and everything else — 401, 5xx, timeout, connection failure, an unconfigured client —
  blocks the retire too (fail closed). The JS had no such step.
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from app.api.errors import ApiError
from app.clients.api_svc import NOT_CONFIGURED, ApiSvcClient, VoiceCharacter, VoiceUsageUnavailable
from app.db.voice_ledger_rules import REMOTE_PUBLICATION_STATUSES
from app.domain.js_values import coalesce, is_js_integer, js_string, js_truthy, obj_get

PUBLICATION_NOT_FOUND = "publication not found"
NOT_CONFIRMED = "발행이 제품 API 에서 확인되지 않았습니다 — 재시도하세요."
UNREACHABLE = "제품 API 에 닿지 못했습니다 — 잠시 뒤 다시 시도하세요."
NEVER_PUBLISHED_REMOTELY = "제품 API 에 발행된 적 없는 Voice 입니다."
UNKNOWN_STATUS = "제품 API 가 알 수 없는 발행 상태를 반환했습니다"
VOICE_IN_USE = "이 Voice 를 쓰는 캐릭터가 있습니다"
CHANGE_IN_API_SVC = "api-svc 어드민에서 먼저 바꾸세요."


class PublishError(ApiError):
    """A publication failure. ``upstream_status``/``publication_id``/``outcome`` say what the
    remote answered and what the pending row became; the HTTP body carries only the message."""

    def __init__(
        self,
        status: int,
        message: str,
        *,
        upstream_status: int | None = None,
        publication_id: str | None = None,
        outcome: str | None = None,
    ) -> None:
        super().__init__(status, message)
        self.upstream_status = upstream_status
        self.publication_id = publication_id
        self.outcome = outcome


class VoiceInUseError(ApiError):
    """Retire refused: characters still point at this Voice. The route adds ``characters``."""

    def __init__(self, characters: list[VoiceCharacter]) -> None:
        labels = ", ".join(character.label for character in characters)
        super().__init__(409, f"{VOICE_IN_USE}: {labels} — {CHANGE_IN_API_SVC}")
        self.characters = characters


def error_message(error: BaseException) -> str:
    """``error.message`` — the sentence the JS put into ``last_error`` and its own message."""

    message = getattr(error, "message", None)
    return str(error) if message is None else str(message)


def upstream_status_of(error: BaseException) -> Any:
    return getattr(error, "upstream_status", None)


class VoicePublisher:
    def __init__(
        self,
        ledger: Any,
        voice_svc: Any,
        api_svc: ApiSvcClient | None = None,
    ) -> None:
        if ledger is None or voice_svc is None:
            raise ValueError("VoicePublisher requires ledger and voice_svc")
        self._ledger = ledger
        self._voice_svc = voice_svc
        self._api_svc = api_svc

    # ── phase 3 ──────────────────────────────────────────────────────────────

    async def _complete(self, ledger: Any, publication_id: Any, result: Any) -> dict[str, Any]:
        completed = await ledger.complete_publication(publication_id, result)
        publication = completed["publication"]
        return {
            "publication": {
                "id": publication["id"],
                "version": publication["version"],
                "voice_version_id": publication["voice_version_id"],
                "published_at": publication["published_at"],
                "replayed": js_truthy(obj_get(result, "replayed")),
            },
            "voice": completed["voice"],
        }

    async def _send(
        self, ledger: Any, publication: Mapping[str, Any], payload: Any
    ) -> dict[str, Any]:
        """Phase 2 + 3. 4xx closes the publication as failed; anything else leaves it pending."""

        publication_id = publication["id"]
        try:
            result = await self._voice_svc.publish(
                publication["voice_id"], payload, idempotency_key=publication_id
            )
        except Exception as error:
            upstream = upstream_status_of(error)
            message = error_message(error)
            if is_js_integer(upstream) and 400 <= upstream < 500:
                body = getattr(error, "upstream_body", None)
                await ledger.fail_publication(
                    publication_id,
                    {"error": message, "response": {"upstream_status": upstream, "body": body}},
                )
                detail = coalesce(body, message)
                raise PublishError(
                    502,
                    f"제품 API 가 발행을 거절했습니다 ({upstream}): {js_string(detail)}",
                    upstream_status=upstream,
                    publication_id=publication_id,
                    outcome="failed",
                ) from error
            await ledger.retryable_publication(publication_id, {"error": message})
            raise PublishError(
                502,
                NOT_CONFIRMED,
                upstream_status=upstream if is_js_integer(upstream) else None,
                publication_id=publication_id,
                outcome="pending",
            ) from error
        return await self._complete(ledger, publication_id, result)

    # ── publish ──────────────────────────────────────────────────────────────

    async def publish(self, voice_id: Any, body: Any = None) -> dict[str, Any]:
        body = body if body is not None else {}

        async def work(ledger: Any) -> dict[str, Any]:
            begun = await ledger.begin_publication(
                voice_id,
                {
                    "expected_revision": obj_get(body, "expected_revision"),
                    "published_by": obj_get(body, "published_by"),
                },
            )
            return await self._send(ledger, begun["publication"], begun["payload"])

        return await self._with_lock(voice_id, work)

    # ── retry ────────────────────────────────────────────────────────────────

    async def retry(self, voice_id: Any, publication_id: Any) -> dict[str, Any]:
        """Resume a pending publication.

        The product API's publication history is checked first: when it already holds this
        publication id only the response was lost, so the local row is closed without sending
        anything again. Otherwise the same payload goes out under the same idempotency key.
        """

        async def work(ledger: Any) -> dict[str, Any]:
            publication = await ledger.get_publication(voice_id, publication_id)
            if not publication:
                raise PublishError(404, PUBLICATION_NOT_FOUND)
            status = publication["status"]
            if status != "pending":
                raise PublishError(409, f"publication is {js_string(status)}, not pending")
            replayed = await self._reconcile(ledger, voice_id, publication_id)
            if replayed is not None:
                return await self._complete(ledger, publication_id, replayed)
            return await self._send(ledger, publication, publication["payload"])

        return await self._with_lock(voice_id, work)

    async def _reconcile(
        self, ledger: Any, voice_id: Any, publication_id: Any
    ) -> dict[str, Any] | None:
        """The remote's record of this publication, or ``None`` when it must be sent again."""

        try:
            remote = await self._voice_svc.published(voice_id)
        except Exception as error:
            upstream = upstream_status_of(error)
            # 404 = never published yet (normal). Any other status resurfaces on the resend.
            if upstream != 404 and not js_truthy(upstream):
                await ledger.retryable_publication(publication_id, {"error": error_message(error)})
                raise PublishError(
                    502, UNREACHABLE, publication_id=publication_id, outcome="pending"
                ) from error
            return None
        status = obj_get(remote, "publication_status")
        if not isinstance(status, str) or status not in REMOTE_PUBLICATION_STATUSES:
            # Behavior change: name the status instead of reporting "could not reach".
            detail = f"{UNKNOWN_STATUS}: {js_string(status)}"
            await ledger.retryable_publication(publication_id, {"error": detail})
            raise PublishError(502, detail, publication_id=publication_id, outcome="pending")
        already = next(
            (
                version
                for version in coalesce(obj_get(remote, "versions"), [])
                if obj_get(obj_get(version, "source"), "publication_id") == publication_id
            ),
            None,
        )
        if already is None:
            return None
        return {
            "voice_id": voice_id,
            "voice_version_id": obj_get(already, "id"),
            "version": obj_get(already, "version"),
            "publication_status": status,
            "replayed": True,
        }

    # ── retire ───────────────────────────────────────────────────────────────

    async def retire(self, voice_id: Any) -> dict[str, Any]:
        """Take the Voice out of service: local preflight, character guard, remote, local mirror."""

        async def work(ledger: Any) -> dict[str, Any]:
            await ledger.prepare_retirement(voice_id)
            await self.assert_unused(voice_id)
            try:
                await self._voice_svc.retire(voice_id)
            except Exception as error:
                upstream = upstream_status_of(error)
                if upstream == 404:
                    raise PublishError(409, NEVER_PUBLISHED_REMOTELY) from error
                raise PublishError(
                    502,
                    f"제품 API retire 실패: {error_message(error)}",
                    upstream_status=upstream if is_js_integer(upstream) else None,
                ) from error
            return {"voice": await ledger.mark_retired(voice_id)}

        return await self._with_lock(voice_id, work)

    async def assert_unused(self, voice_id: Any) -> None:
        """Fail closed unless api-svc confirms, with a 200, that no character uses this Voice.

        Known limitation (accepted, api-svc ADR-0018): nothing locks between this lookup and the
        retire, so a character assigned in that window is not seen.
        """

        if self._api_svc is None:
            raise ApiError(503, NOT_CONFIGURED)
        try:
            characters = await self._api_svc.voice_characters(voice_id)
        except VoiceUsageUnavailable as error:
            raise ApiError(coalesce(error.status, 502), error.message) from error
        if characters:
            raise VoiceInUseError(characters)

    # ── lock ─────────────────────────────────────────────────────────────────

    async def _with_lock(
        self, voice_id: Any, work: Callable[[Any], Awaitable[dict[str, Any]]]
    ) -> dict[str, Any]:
        """One publish/retry/retire per voice at a time; contention is 409, never a wait."""

        return await self._ledger.with_publication_lock(voice_id, work)

"""publish · retry · retire · delete — the local ledger and the product API, kept in step.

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

**Delete** (:meth:`VoicePublisher.delete`) is the one destructive verb. A Voice that was ever
published must be retired first (the ledger and the product API both refuse ``active``); one that
never was has no product row and is the ledger's alone. Order under the per-voice lock: local
preflight → the same character guard → product ``DELETE`` (a 404 there means "already gone" and
is what makes a re-run after a half failure idempotent) → the ledger's rows. Only then, outside
the lock and best effort, the production objects on S3 and — opt-in — the Fish clone models
nobody else references. Those two cannot be re-run once the rows are gone, so the intent is
logged before them and the outcome after.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from app.api.errors import ApiError
from app.clients.api_svc import NOT_CONFIGURED, ApiSvcClient, VoiceCharacter, VoiceUsageUnavailable
from app.clients.fish import MISSING_KEY_PURGE, delete_voice_model, get_voice_model
from app.db.voice_ledger_rules import PROVIDER_LABEL_LIMITS, REMOTE_PUBLICATION_STATUSES
from app.domain.js_values import coalesce, is_js_integer, js_string, js_truthy, obj_get
from app.storage.keys import GENERATION_JOB_PREFIX, VOICE_DESIGN_PREFIX

logger = logging.getLogger(__name__)

PUBLICATION_NOT_FOUND = "publication not found"
NOT_CONFIRMED = "발행이 제품 API 에서 확인되지 않았습니다 — 재시도하세요."
UNREACHABLE = "제품 API 에 닿지 못했습니다 — 잠시 뒤 다시 시도하세요."
NEVER_PUBLISHED_REMOTELY = "제품 API 에 발행된 적 없는 Voice 입니다."
UNKNOWN_STATUS = "제품 API 가 알 수 없는 발행 상태를 반환했습니다"
VOICE_IN_USE = "이 Voice 를 쓰는 캐릭터가 있습니다"
CHANGE_IN_API_SVC = "api-svc 어드민에서 먼저 바꾸세요."
REMOTE_DELETE_FAILED = "제품 API delete 실패"
MISSING_KEY_READ = "FISH_AUDIO_API_KEY 가 없어 Fish 모델 정보를 읽을 수 없습니다."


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
        *,
        objects: Any = None,
        fish_api_key: str | None = None,
        delete_model: Any = delete_voice_model,
        read_model: Any = get_voice_model,
    ) -> None:
        if ledger is None or voice_svc is None:
            raise ValueError("VoicePublisher requires ledger and voice_svc")
        self._ledger = ledger
        self._voice_svc = voice_svc
        self._api_svc = api_svc
        # Delete only: the S3 store for production objects and the Fish key for the opt-in purge.
        self._objects = objects
        self._fish_api_key = fish_api_key
        self._delete_model = delete_model
        self._read_model = read_model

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

    # ── human-readable labels ────────────────────────────────────────────────

    async def update_labels(self, voice_id: Any, body: Any) -> dict[str, Any]:
        """Service name and description: the ledger first, then — if the product holds the Voice —
        the product's PATCH (no new version). A product failure leaves the ledger changed and says
        so; saving again re-sends (the PATCH replaces both fields)."""

        voice = await self._ledger.update_voice_labels(voice_id, body)
        if voice.get("publication_status") not in REMOTE_PUBLICATION_STATUSES:
            return {"voice": voice, "product": "not_published"}
        labels = {key: voice.get(key) for key in ("display_name", "description")}
        try:
            await self._voice_svc.update_labels(voice["id"], labels)
        except Exception as error:
            upstream = upstream_status_of(error)
            raise PublishError(
                502,
                "원장은 고쳤지만 제품 API 반영에 실패했습니다 — 다시 저장하세요: "
                f"{error_message(error)}",
                upstream_status=upstream if is_js_integer(upstream) else None,
            ) from error
        return {"voice": voice, "product": "updated"}

    async def refresh_provider_labels(self, voice_id: Any, baseline_id: Any) -> dict[str, Any]:
        """Read the baseline's Fish model name and description from Fish and keep them on the
        baseline. They reach the product with the next publish (fixed per version)."""

        baseline = await self._ledger.get_baseline(voice_id, baseline_id)
        if baseline is None:
            raise ApiError(404, "baseline not found")
        if not js_truthy(self._fish_api_key):
            raise ApiError(503, MISSING_KEY_READ)
        try:
            model = await self._read_model(
                api_key=self._fish_api_key, reference_id=baseline["provider_reference_id"]
            )
        except Exception as error:
            upstream = upstream_status_of(error) or getattr(error, "status", None)
            raise ApiError(
                502, f"Fish 모델 정보를 읽지 못했습니다 ({upstream}): {error_message(error)}"
            ) from error
        labels = {
            key: (js_string(model.get(source)).strip()[:limit] or None)
            if model.get(source) is not None
            else None
            for (key, limit), source in zip(
                PROVIDER_LABEL_LIMITS.items(), ("title", "description"), strict=True
            )
        }
        saved = await self._ledger.set_baseline_provider_labels(voice_id, baseline_id, labels)
        return {"baseline": saved}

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

    # ── delete ───────────────────────────────────────────────────────────────

    async def delete(self, voice_id: Any, *, purge_remote: bool = False) -> dict[str, Any]:
        """Hard delete. Under the lock: preflight, character guard, product ``DELETE`` (only if
        the Voice was ever published), ledger rows. After commit, best effort: S3 prefixes and,
        with ``purge_remote``, the Fish models no surviving row references."""

        # Refuse before anything is gone — a 503 after the rows are deleted would be a lie.
        if purge_remote and not js_truthy(self._fish_api_key):
            raise ApiError(503, MISSING_KEY_PURGE)

        async def work(ledger: Any) -> dict[str, Any]:
            voice = await ledger.prepare_deletion(voice_id)
            await self.assert_unused(voice_id)
            remote: Any = None
            if js_truthy(obj_get(voice, "published_version")):
                try:
                    remote = await self._voice_svc.delete(voice_id)
                except Exception as error:
                    upstream = upstream_status_of(error)
                    # 404: the product already lost it (an earlier run died after this step).
                    # This one rule is what makes the whole delete re-runnable.
                    if upstream != 404:
                        raise PublishError(
                            502,
                            f"{REMOTE_DELETE_FAILED}: {error_message(error)}",
                            upstream_status=upstream if is_js_integer(upstream) else None,
                        ) from error
            removed = await ledger.delete_voice(voice_id)
            return {**removed, "remote": remote}

        removed = await self._with_lock(voice_id, work)
        voice = removed["voice"]
        prefixes = [f"{VOICE_DESIGN_PREFIX}{design_id}/" for design_id in removed["design_ids"]]
        prefixes += [f"{GENERATION_JOB_PREFIX}{job_id}/" for job_id in removed["job_ids"]]
        fish_targets = (
            await self._ledger.unreferenced_models(removed["fish_candidates"])
            if purge_remote
            else []
        )
        deleted = {
            "voice_id": js_string(voice["id"]),
            "name": voice.get("name"),
            "published_version": voice.get("published_version"),
            "design_ids": removed["design_ids"],
            "job_ids": removed["job_ids"],
        }
        published_openings = coalesce(obj_get(removed["remote"], "published_openings"), 0)
        # The rows are gone; what follows cannot be re-run. Say what is about to happen first.
        self._log(
            "voice.delete.intent",
            {
                **deleted,
                "prefixes": prefixes,
                "fish": fish_targets,
                "published_openings": published_openings,
            },
        )
        objects = await self._purge_objects(prefixes)
        fish = await self._purge_fish(fish_targets) if purge_remote else None
        self._log(
            "voice.delete.result",
            {"voice_id": deleted["voice_id"], "objects": objects, "fish": fish},
        )
        return {
            "deleted": deleted,
            "published_openings": published_openings,
            "objects": objects,
            "fish": fish,
        }

    async def _purge_objects(self, prefixes: list[str]) -> dict[str, Any]:
        """Every listed prefix, one at a time; a prefix that raises counts as failed whole."""

        listed, failed = 0, []
        if self._objects is None:
            return {"prefixes": prefixes, "listed": 0, "failed": list(prefixes)}
        for prefix in prefixes:
            try:
                result = await self._objects.delete_prefix(prefix)
            except Exception as error:  # noqa: BLE001 - best effort; the log is the ledger now
                logger.warning("voice.delete S3 prefix 실패 %s: %s", prefix, error)
                failed.append(prefix)
                continue
            listed += int(result.get("listed") or 0)
            failed.extend(result.get("failed") or [])
        return {"prefixes": prefixes, "listed": listed, "failed": failed}

    async def _purge_fish(self, references: list[str]) -> dict[str, Any]:
        removed, failed = [], []
        for reference in references:
            try:
                await self._delete_model(api_key=self._fish_api_key, reference_id=reference)
            except Exception as error:  # noqa: BLE001 - best effort, as the pipeline's re-clone
                logger.warning("voice.delete Fish 모델 삭제 실패 %s: %s", reference, error)
                failed.append(reference)
                continue
            removed.append(reference)
        return {"targets": references, "removed": removed, "failed": failed}

    @staticmethod
    def _log(event: str, payload: Mapping[str, Any]) -> None:
        # No structured logger in this backend (stdlib logging) — one JSON line per event.
        logger.info("%s %s", event, json.dumps(payload, ensure_ascii=False, default=str))

    # ── lock ─────────────────────────────────────────────────────────────────

    async def _with_lock(
        self, voice_id: Any, work: Callable[[Any], Awaitable[dict[str, Any]]]
    ) -> dict[str, Any]:
        """One publish/retry/retire/delete per voice at a time; contention is 409, never a wait."""

        return await self._ledger.with_publication_lock(voice_id, work)

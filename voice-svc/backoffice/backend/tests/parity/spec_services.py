"""Specs for the Task 3 services — the 40 golden cases Task 0 captured from the JS services.

- ``backoffice-backend/voice-publisher.json`` (25) — the two-phase publish state machine, driven
  by the same recording ledger and product-API fakes the capture used.
- ``backoffice-backend/voice-audition.json`` (12) — candidate audition, with a fake synthesizer.
- ``backoffice-backend/pg-voices-build-payload.json`` (3) — the publish body, which lives in
  ``app.db.voice_ledger_rules`` (the JS built it in the unexported ``buildPayload``).

No socket is opened and no paid API is called.

Two things the replay makes explicit:

- **The retire guard is not in the call log.** ``app.services.voice_publisher`` asks api-svc which
  characters use a Voice before retiring it (plan item (c)); the JS had no such collaborator, so
  the goldens cannot record it. The fake here confirms "unused" and stays out of the log, and
  ``tests/test_services_voice_publisher.py`` covers the guard's own branches.
- **Three cases are superseded**, not replayed: the two constructor guards (a factory became a
  class, so the message names the Python collaborators) and the unknown remote publication status
  (now named instead of swallowed). See ``tests/parity/inventory.py``.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from typing import Any

from app.db.voice_ledger_rules import build_payload
from app.services.voice_audition import VoiceAudition
from app.services.voice_publisher import VoicePublisher

from .golden import JsError, Spec, named, scenario_check

# The capture's fake key and its "the ledger row is already closed" error.
FISH_KEY = "fish-key-FAKE"
FAKE_KEY_PLACEHOLDER = "<fake>"
LEDGER_CONFLICT = "publication is not pending"
DEFAULT_UPSTREAM_BODY = "nope"


class Log:
    """The ordered call log across every fake, in the JS names the goldens recorded."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def record(self, method: str, args: list[Any]) -> None:
        self.calls.append({"method": method, "args": args})


def remote_error(spec: dict[str, Any]) -> JsError:
    """The error the product-API fake threw: ``{upstream, body?}`` or ``{message, status?}``."""

    if "upstream" in spec:
        status = spec["upstream"]
        body = spec.get("body", DEFAULT_UPSTREAM_BODY)
        return JsError(
            {
                "name": "Error",
                "message": f"제품 API {status}: {body}",
                "status": 502,
                "upstream_status": status,
                "upstream_body": body,
            }
        )
    payload: dict[str, Any] = {"name": "Error", "message": spec.get("message", "")}
    if "status" in spec:
        payload["status"] = spec["status"]
    return JsError(payload)


def ledger_error(text: str) -> JsError:
    """``"conflict"`` is the capture's already-terminal row; anything else is a plain Error."""

    if text == "conflict":
        return JsError({"name": "Error", "message": LEDGER_CONFLICT, "status": 409})
    return JsError({"name": "Error", "message": text})


class FakeLedger:
    """The recording ledger stub of ``tests/voice-publisher.test.mjs``, in Python names."""

    def __init__(self, log: Log, fakes: dict[str, Any], constants: dict[str, Any]) -> None:
        self._log = log
        self._fakes = fakes
        self.voice_id = constants["VOICE_ID"]
        self.publication_id = constants["PUBLICATION_ID"]
        self.payload = constants["PAYLOAD"]
        self.pending = {
            "id": self.publication_id,
            "voice_id": self.voice_id,
            "status": "pending",
            "payload": self.payload,
        }

    def _scripted(self, js_name: str, default: Any) -> Any:
        spec = self._fakes.get(js_name)
        if spec is None:
            return copy.deepcopy(default)
        if "throws" in spec:
            raise ledger_error(spec["throws"])
        return copy.deepcopy(spec["returns"])

    async def with_publication_lock(self, voice_id: Any, work: Any) -> Any:
        self._log.record("ledger.withPublicationLock", [voice_id, work])
        return await work(self)

    async def begin_publication(self, voice_id: Any, body: Any) -> Any:
        self._log.record("ledger.beginPublication", [voice_id, body])
        return self._scripted(
            "beginPublication", {"publication": self.pending, "payload": self.payload}
        )

    async def complete_publication(self, publication_id: Any, response: Any) -> Any:
        self._log.record("ledger.completePublication", [publication_id, response])
        answer = response if isinstance(response, dict) else {}
        version = answer.get("version")
        return self._scripted(
            "completePublication",
            {
                "publication": {
                    "id": publication_id,
                    "version": version,
                    "voice_version_id": answer.get("voice_version_id"),
                    "published_at": "now",
                },
                "voice": {"id": self.voice_id, "published_version": version},
            },
        )

    async def fail_publication(self, publication_id: Any, body: Any) -> Any:
        self._log.record("ledger.failPublication", [publication_id, body])
        return self._scripted("failPublication", {"id": publication_id, "status": "failed"})

    async def retryable_publication(self, publication_id: Any, body: Any) -> Any:
        self._log.record("ledger.retryablePublication", [publication_id, body])
        return self._scripted("retryablePublication", {"id": publication_id, "status": "pending"})

    async def get_publication(self, voice_id: Any, publication_id: Any) -> Any:
        self._log.record("ledger.getPublication", [voice_id, publication_id])
        return self._scripted("getPublication", self.pending)

    async def prepare_retirement(self, voice_id: Any) -> Any:
        self._log.record("ledger.prepareRetirement", [voice_id])
        return self._scripted(
            "prepareRetirement", {"id": voice_id, "publication_status": "active"}
        )

    async def mark_retired(self, voice_id: Any) -> Any:
        self._log.record("ledger.markRetired", [voice_id])
        return self._scripted("markRetired", {"id": voice_id, "publication_status": "inactive"})


class FakeVoiceSvc:
    def __init__(self, log: Log, fakes: dict[str, Any]) -> None:
        self._log = log
        self._fakes = fakes

    def _scripted(self, name: str) -> Any:
        spec = self._fakes.get(name)
        if spec is None:
            raise AssertionError(f"voiceSvc.{name} was called but not scripted")
        if "throws" in spec:
            raise remote_error(spec["throws"])
        return copy.deepcopy(spec["returns"])

    async def publish(self, voice_id: Any, payload: Any, *, idempotency_key: Any = None) -> Any:
        # The JS took an options object; the port takes a keyword. The log keeps the JS shape.
        self._log.record(
            "voiceSvc.publish", [voice_id, payload, {"idempotencyKey": idempotency_key}]
        )
        return self._scripted("publish")

    async def published(self, voice_id: Any) -> Any:
        self._log.record("voiceSvc.published", [voice_id])
        return self._scripted("published")

    async def retire(self, voice_id: Any) -> Any:
        self._log.record("voiceSvc.retire", [voice_id])
        return self._scripted("retire")


class UnusedVoice:
    """The retire guard's api-svc client, answering "no character uses this Voice"."""

    async def voice_characters(self, _voice_id: Any) -> list[Any]:
        return []


def publisher_scenario(method: str) -> Callable[[Any], dict[str, Any]]:
    async def run(inp: dict[str, Any]) -> dict[str, Any]:
        log = Log()
        fakes = inp.get("fakes", {})
        ledger = FakeLedger(log, fakes.get("ledger", {}), inp["constants"])
        voice_svc = FakeVoiceSvc(log, fakes.get("voiceSvc", {}))
        service = VoicePublisher(ledger, voice_svc, UnusedVoice())
        try:
            value = await getattr(service, method)(*inp["args"])
        except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
            return {"value": None, "error": error, "calls": log.calls}
        return {"value": value, "error": None, "calls": log.calls}

    return lambda inp: asyncio.run(run(inp))


# ----- backoffice-backend/voice-audition.json --------------------------------------------------


class AuditionLedger:
    def __init__(self, log: Log, target: Any) -> None:
        self._log = log
        self._target = target

    async def audition_target(self, voice_id: Any, body: Any) -> Any:
        self._log.record("ledger.auditionTarget", [voice_id, body])
        return copy.deepcopy(self._target)


class AuditionVoiceSvc:
    def __init__(self, log: Log, recipe: Any) -> None:
        self._log = log
        self._recipe = recipe

    async def recipe(self) -> Any:
        self._log.record("voiceSvc.recipe", [])
        if isinstance(self._recipe, dict) and set(self._recipe) == {"throws"}:
            raise JsError({"name": "Error", "message": self._recipe["throws"]})
        return copy.deepcopy(self._recipe)


class FakeSpeech:
    """What the Fish client returns: the goldens record the stream's presence, not its bytes."""

    content_type = "audio/mpeg"

    async def aclose(self) -> None:
        return None


def audition_synthesizer(log: Log) -> Callable[..., Any]:
    async def synthesize(**kwargs: Any) -> FakeSpeech:
        log.record(
            "synthesize",
            [
                {
                    "apiKey": kwargs["api_key"],
                    "endpoint": kwargs["endpoint"],
                    "model": kwargs["model"],
                    "request": kwargs["request"],
                }
            ],
        )
        return FakeSpeech()

    return synthesize


def _api_key(value: Any) -> Any:
    return FISH_KEY if value == FAKE_KEY_PLACEHOLDER else value


async def _run_audition(inp: dict[str, Any]) -> dict[str, Any]:
    log = Log()
    service = VoiceAudition(
        AuditionLedger(log, inp.get("target")),
        AuditionVoiceSvc(log, inp.get("recipe")),
        api_key=_api_key(inp.get("apiKey")),
        synthesize=audition_synthesizer(log),
    )
    try:
        result = await service.speak(inp["voiceId"], inp.get("body"))
    except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
        return {"value": None, "error": error, "calls": log.calls}
    value = {"contentType": result.content_type, "body": "stream", "headers": result.headers}
    return {"value": value, "error": None, "calls": log.calls}


def audition_enabled(inp: dict[str, Any]) -> list[bool]:
    """``enabled`` for each key in turn (the JS read the flag off the returned object)."""

    ledger, voice_svc = AuditionLedger(Log(), None), AuditionVoiceSvc(Log(), None)
    return [
        VoiceAudition(ledger, voice_svc, api_key=_api_key(key)).enabled for key in inp["apiKey"]
    ]


FILES = {
    "backoffice-backend/voice-publisher.json": {
        "functions": {
            "createVoicePublisher.publish": Spec(
                publisher_scenario("publish"), check=scenario_check
            ),
            "createVoicePublisher.retry": Spec(publisher_scenario("retry"), check=scenario_check),
            "createVoicePublisher.retire": Spec(
                publisher_scenario("retire"), check=scenario_check
            ),
        },
    },
    "backoffice-backend/voice-audition.json": {
        "functions": {
            "createVoiceAudition.speak": Spec(
                lambda inp: asyncio.run(_run_audition(inp)), check=scenario_check
            ),
            "createVoiceAudition": Spec(audition_enabled),
        },
    },
    "backoffice-backend/pg-voices-build-payload.json": {
        "functions": {"buildPayload": Spec(named(build_payload))},
    },
}

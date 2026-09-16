"""Specs for the Task 4b network clients — the 23 golden cases Task 4a deferred.

Three scenario functions, each driven by a fake:

- ``backoffice-backend/fish-tts.json`` ``requestSpeech`` (7) — fake ``httpx`` transport.
- ``voice-lab-evaluation/ab-tts.json`` ``createTtsCaller.send`` (8) — fake ``request_audio``.
- ``voice-lab-lib/script-generation.json`` ``requestScriptGeneration`` (8) — stub Responses client.

No socket is opened and no paid API is called.

Two JS artefacts the fakes reproduce, because the goldens recorded the JS ``Response`` object
rather than the wire:

- ``new Response("<string>")`` sets ``content-type: text/plain;charset=UTF-8`` when the fake gave
  no headers, which is what the "missing content-type" case returns.
- ``new Response(null)`` has no body at all; on the wire that is ``content-length: 0``, which is
  what the port treats as "Fish Audio 응답 본문이 없습니다.".

The A/B retry waits one second in the JS; the fake sleep here returns immediately.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import httpx

from app.clients.fish import create_ab_tts_caller, request_speech
from app.clients.openai_client import request_script_generation
from app.domain.voice.script_generation import DEFAULT_SCRIPT_BRIEF, SCRIPT_EMOTION_TARGETS

from .golden import JsError, Spec, scenario_check

# The capture called send() with this output path and the fake echoed it back.
AB_OUTPUT_PATH = "out.mp3"
# The model the script-generation capture used (the goldens record it as `request_model`).
SCRIPT_MODEL = "gpt-5.6-luna"
# `"$valid"` in a recorded response stands for this payload, the capture's valid script.
VALID_SCRIPT = {
    "title": "마지막 통화",
    "summary": "한 통화 안에서 다양한 감정이 이어지는 장면",
    "lines": [
        {"index": index, "intended_emotion": emotion, "text": f"테스트 대사 {index + 1}."}
        for index, emotion in enumerate(SCRIPT_EMOTION_TARGETS)
    ],
}
VALID_SCRIPT_JSON = json.dumps(VALID_SCRIPT, ensure_ascii=False)

# The JS fakes recorded only the headers the client sets.
RECORDED_HEADERS = ("Authorization", "Content-Type", "model")

Scenario = dict[str, Any]


def _scenario(run: Callable[[Any], Awaitable[Scenario]]) -> Callable[[Any], Scenario]:
    """Run the async scenario and hand ``{value, error, calls}`` to the checker."""

    return lambda inp: asyncio.run(run(inp))


# The scenario comparator lives in golden.py: tests/parity/spec_services.py replays the same
# `{outcome, calls}` shape for the Task 3 services.
_scenario_check = scenario_check


def _next(replies: list[Any]) -> Any:
    """The JS fakes returned the last scripted reply for every further call."""

    return replies.pop(0) if len(replies) > 1 else replies[0]


# ----- backoffice-backend/fish-tts.json :: requestSpeech ---------------------------------------


def _fake_response(fake: dict[str, Any]) -> httpx.Response:
    status = fake.get("status", 200)
    headers = dict(fake.get("headers") or {})
    extensions: dict[str, Any] = {}
    if "statusText" in fake:
        extensions["reason_phrase"] = str(fake["statusText"]).encode("ascii")
    body = fake.get("body")
    if body is None:
        headers.setdefault("content-length", "0")
        return httpx.Response(status, headers=headers, extensions=extensions)
    headers.setdefault("content-type", "text/plain;charset=UTF-8")
    return httpx.Response(
        status, content=str(body).encode("utf-8"), headers=headers, extensions=extensions
    )


async def _run_request_speech(inp: dict[str, Any]) -> Scenario:
    args, fake = inp["args"], inp["fake_response"]
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        request.read()
        calls.append(
            {
                "url": str(request.url),
                "method": request.method,
                "headers": {
                    name: request.headers[name]
                    for name in RECORDED_HEADERS
                    if name in request.headers
                },
                "body": json.loads(request.content),
                # The JS passed AbortSignal.timeout(); httpx carries the timeout the same way.
                "has_signal": bool(request.extensions.get("timeout")),
            }
        )
        if "throw" in fake:
            raise JsError({"name": "Error", "message": fake["throw"]})
        return _fake_response(fake)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        try:
            speech = await request_speech(
                api_key=args.get("apiKey"),
                endpoint=args["endpoint"],
                model=args["model"],
                request=args["request"],
                client=client,
            )
        except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
            return {"value": None, "error": error, "calls": calls}
        # The golden records the presence of the stream, not its bytes.
        value = {"contentType": speech.content_type, "body": {"$stream": True}}
        await speech.aclose()
        return {"value": value, "error": None, "calls": calls}


# ----- voice-lab-evaluation/ab-tts.json :: createTtsCaller.send --------------------------------


async def _run_ab_send(inp: dict[str, Any]) -> Scenario:
    options, call = inp["options"], inp["call"]
    replies = list(inp["fake_request_audio"])
    calls: list[dict[str, Any]] = []

    async def fake_request_audio(**kwargs: Any) -> Any:
        calls.append(
            {
                "endpoint": kwargs["endpoint"],
                "apiKey": kwargs["api_key"],
                "model": kwargs["model"],
                "request": kwargs["request"],
                "outputPath": kwargs["output_path"],
            }
        )
        reply = _next(replies)
        if "throw" in reply:
            raise JsError({"name": "Error", **reply["throw"]})
        return reply["return"]

    async def no_sleep(_seconds: float) -> None:
        return None

    try:
        caller = create_ab_tts_caller(
            recipe=options.get("recipe"),
            voice_set=options.get("voiceSet"),
            model=options.get("model"),
            api_key=options.get("apiKey"),
            request_audio_impl=fake_request_audio,
            sleep=no_sleep,
        )
        prepared = caller.prepare(
            profile_id=call["profileId"],
            text=call["text"],
            temperature=call.get("temperature"),
            top_p=call.get("topP"),
        )
        record = None if call.get("useRecord") is False else prepared["record"]
        value = await caller.send(
            payload=prepared["payload"], record=record, output_path=AB_OUTPUT_PATH
        )
    except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
        return {"value": None, "error": error, "calls": calls}
    return {"value": value, "error": None, "calls": calls}


# ----- voice-lab-lib/script-generation.json :: requestScriptGeneration -------------------------


class _StubResponses:
    """``client.responses`` with the SDK's ``create`` surface; records model and timeout."""

    def __init__(self, replies: list[Any], calls: list[dict[str, Any]]) -> None:
        self._replies = replies
        self.calls = calls

    async def create(self, **kwargs: Any) -> Any:
        milliseconds = kwargs["timeout"] * 1000
        self.calls.append(
            {
                "request_model": kwargs.get("model"),
                # The JS option was `{ timeout: <ms> }`; the Python SDK takes seconds.
                "options": {
                    "timeout": int(milliseconds)
                    if float(milliseconds).is_integer()
                    else milliseconds
                },
            }
        )
        reply = _next(self._replies)
        if "throw" in reply:
            raise JsError({"name": "Error", **reply["throw"]})
        fields = {
            key: (VALID_SCRIPT_JSON if value == "$valid" else value)
            for key, value in reply.items()
        }
        return SimpleNamespace(**fields)


async def _run_script_generation(inp: dict[str, Any]) -> Scenario:
    calls: list[dict[str, Any]] = []
    client: Any = None
    if inp.get("client", "missing") == "missing":
        client = SimpleNamespace(responses=_StubResponses(list(inp["responses"]), calls))
    try:
        value = await request_script_generation(
            client=client, model=SCRIPT_MODEL, brief=DEFAULT_SCRIPT_BRIEF
        )
    except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
        return {"value": None, "error": error, "calls": calls}
    return {"value": value, "error": None, "calls": calls}


FILES = {
    "backoffice-backend/fish-tts.json": {
        "functions": {
            "requestSpeech": Spec(_scenario(_run_request_speech), check=_scenario_check),
        },
    },
    "voice-lab-evaluation/ab-tts.json": {
        "functions": {
            "createTtsCaller.send": Spec(_scenario(_run_ab_send), check=_scenario_check),
        },
    },
    "voice-lab-lib/script-generation.json": {
        "functions": {
            "requestScriptGeneration": Spec(
                _scenario(_run_script_generation), check=_scenario_check
            ),
        },
    },
}

"""Test-only JSON subprocess bridge to the real chat FastAPI boundary.

This file is run with the chat repository's interpreter and never imported by the
installed evaluation package. One JSON request document is read from stdin and one
JSON result document is written to stdout.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from fastapi.testclient import TestClient
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.turn_output import character_text_segments
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


class _Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _Lease:
    async def release(self) -> None:
        return None


class _Capacity:
    async def acquire(self) -> _Lease:
        return _Lease()


class _Text:
    def __init__(self, store: RunStore, final_text: str) -> None:
        self.store = store
        self.final_text = final_text

    async def stream(self, job):
        yield "misleading draft"
        persisted = self.store._repository.load_run(job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments("misleading segments"),
            dialogue=self.final_text,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )

    async def stream_opening(self, _job):
        raise AssertionError("probe does not generate an opening")
        yield


def _substitute(value: object, state: dict[str, str]) -> object:
    if isinstance(value, str):
        for key, replacement in state.items():
            value = value.replace("{" + key + "}", replacement)
        return value
    if isinstance(value, list):
        return [_substitute(item, state) for item in value]
    if isinstance(value, dict):
        return {str(key): _substitute(item, state) for key, item in value.items()}
    return value


def main() -> int:
    command = json.loads(sys.stdin.read())
    final_text = command.get("generatedText", "  exact committed\ntext  ")
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    app_module._store = store
    app_module._inline_generation = InlineGenerationService(
        store._repository,
        text=_Text(store, final_text),
        capacity=_Capacity(),
        calls=_Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
        text_only_beta=True,
    )
    results: list[dict[str, Any]] = []
    state: dict[str, str] = {}
    with TestClient(app_module.app) as client:
        for raw in command["requests"]:
            request = _substitute(raw, state)
            assert isinstance(request, dict)
            response = client.request(
                request["method"],
                request["path"],
                headers=request.get("headers"),
                json=request.get("body"),
            )
            content_type = response.headers.get("content-type", "")
            body: object
            if "application/json" in content_type:
                body = response.json()
            else:
                body = response.text
            results.append(
                {
                    "statusCode": response.status_code,
                    "contentType": content_type,
                    "requestId": response.headers.get("x-request-id"),
                    "body": body,
                }
            )
            if isinstance(body, dict):
                if isinstance(body.get("runId"), str):
                    state["runId"] = body["runId"]
                if isinstance(body.get("generationJobId"), str):
                    state["generationJobId"] = body["generationJobId"]
            if isinstance(body, str):
                for block in body.split("\n\n"):
                    if "event: accepted" not in block:
                        continue
                    data_line = next(
                        (line for line in block.splitlines() if line.startswith("data: ")), None
                    )
                    if data_line:
                        accepted = json.loads(data_line[6:])
                        state["generationJobId"] = accepted["generationJobId"]
                        state["turnNo"] = str(accepted["turnNo"])
    sys.stdout.write(json.dumps({"responses": results, "state": state}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

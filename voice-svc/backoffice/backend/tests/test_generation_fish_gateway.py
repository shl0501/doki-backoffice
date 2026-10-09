"""FishGateway retries a synthesis call that failed for a transient reason."""

from typing import Any

import httpx
import pytest

from app.clients import fish as fish_api
from app.generation.ports import TRANSIENT_WAITS, FishGateway, is_transient


def gateway(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[Any]
) -> tuple[FishGateway, list[float]]:
    waits: list[float] = []

    async def request_audio(**_: Any) -> dict[str, Any]:
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(fish_api, "request_audio", request_audio)
    return FishGateway(api_key="key", sleep=sleep), waits


async def synthesize(fish: FishGateway, tmp_path: Any) -> Any:
    return await fish.request_audio(
        endpoint="https://fish.example/v1/tts",
        model="s2",
        request={"text": "line"},
        output_path=str(tmp_path / "clips" / "line.mp3"),
    )


def test_what_counts_as_transient() -> None:
    assert is_transient(
        httpx.RemoteProtocolError("Server disconnected without sending a response.")
    )
    assert is_transient(httpx.ReadTimeout("timed out"))
    assert is_transient(fish_api.FishError("bad gateway", status=502))
    assert is_transient(fish_api.FishError("slow down", status=429))
    assert not is_transient(fish_api.FishError("bad request", status=400))
    assert not is_transient(fish_api.FishError("no key"))
    assert not is_transient(ValueError("not a network problem"))


async def test_a_dropped_connection_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    dropped = httpx.RemoteProtocolError("Server disconnected without sending a response.")
    fish, waits = gateway(monkeypatch, [dropped, fish_api.FishError("502", status=502), {"ok": 1}])
    assert await synthesize(fish, tmp_path) == {"ok": 1}
    assert waits == list(TRANSIENT_WAITS)


async def test_a_refusal_is_not_retried(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    fish, waits = gateway(monkeypatch, [fish_api.FishError("bad request", status=400), {"ok": 1}])
    with pytest.raises(fish_api.FishError):
        await synthesize(fish, tmp_path)
    assert waits == []


async def test_it_gives_up_after_the_last_wait(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    dropped = httpx.ConnectError("no route")
    fish, waits = gateway(monkeypatch, [dropped] * (len(TRANSIENT_WAITS) + 1))
    with pytest.raises(httpx.ConnectError):
        await synthesize(fish, tmp_path)
    assert waits == list(TRANSIENT_WAITS)

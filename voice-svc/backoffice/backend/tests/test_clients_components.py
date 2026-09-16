"""Client assembly: settings precedence, boot warnings, secret redaction and the app wiring."""

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.api_svc import ApiSvcClient
from app.clients.components import (
    API_SVC_MISSING,
    FISH_KEY_MISSING,
    FISH_KEY_PRESENT,
    VOICE_SVC_TOKEN_FALLBACK,
    Clients,
    build_api_svc_client,
    build_clients,
    build_openai_client,
    build_voice_svc_client,
    startup_lines,
    voice_svc_base,
    voice_svc_token,
)
from app.clients.fish import PROBE_NOT_WIRED, request_audio
from app.clients.voice_svc import DEFAULT_BASE, VoiceSvcClient
from app.config import Settings
from app.main import create_app
from app.media.ffmpeg import PROBE_BINARY_MISSING_REASON, FfmpegClient
from tests.conftest import StubStorage

FISH_KEY = "fish-key-test-value"
OPENAI_KEY = "openai-key-test-value"
ADMIN_TOKEN = "api-svc-admin-token-value"
BACKOFFICE_TOKEN = "voice-svc-backoffice-token-value"


def settings(**kwargs: Any) -> Settings:
    return Settings(**kwargs)


def test_voice_svc_base_falls_back_to_the_older_env_name() -> None:
    assert voice_svc_base(settings()) == DEFAULT_BASE
    assert voice_svc_base(settings(emotion_voice_server="http://fallback:8787")) == (
        "http://fallback:8787"
    )
    assert (
        voice_svc_base(
            settings(voice_svc_base="http://primary:8787/", emotion_voice_server="http://old:8787")
        )
        == "http://primary:8787"
    )


def test_voice_svc_token_falls_back_to_the_api_token() -> None:
    assert voice_svc_token(settings()) is None
    assert voice_svc_token(settings(api_token="shared")) == "shared"
    assert (
        voice_svc_token(settings(api_token="shared", voice_svc_backoffice_token=BACKOFFICE_TOKEN))
        == BACKOFFICE_TOKEN
    )


def test_build_voice_svc_client_uses_the_resolved_base() -> None:
    client = build_voice_svc_client(settings(emotion_voice_server="http://fallback:8787/"))
    assert isinstance(client, VoiceSvcClient)
    assert client.base == "http://fallback:8787"


def test_api_svc_client_needs_both_settings() -> None:
    assert build_api_svc_client(settings()) is None
    assert build_api_svc_client(settings(api_svc_base_url="http://api-svc:8000")) is None
    assert build_api_svc_client(settings(api_svc_admin_token=ADMIN_TOKEN)) is None
    client = build_api_svc_client(
        settings(api_svc_base_url="http://api-svc:8000/", api_svc_admin_token=ADMIN_TOKEN)
    )
    assert isinstance(client, ApiSvcClient)
    assert client.base_url == "http://api-svc:8000"


def test_openai_client_is_none_without_a_key() -> None:
    assert build_openai_client(settings()) is None
    client = build_openai_client(settings(openai_api_key=OPENAI_KEY))
    assert hasattr(client, "responses")


def test_build_clients_carries_the_keys_without_failing_on_missing_ones() -> None:
    clients = build_clients(settings())
    assert isinstance(clients.voice_svc, VoiceSvcClient)
    assert clients.api_svc is None
    assert clients.fish_api_key is None
    assert clients.fish_enabled is False
    assert clients.api_svc_enabled is False

    configured = build_clients(
        settings(
            fish_audio_api_key=FISH_KEY,
            openai_api_key=OPENAI_KEY,
            api_svc_base_url="http://api-svc:8000",
            api_svc_admin_token=ADMIN_TOKEN,
        )
    )
    assert configured.fish_api_key == FISH_KEY
    assert configured.openai_api_key == OPENAI_KEY
    assert configured.fish_enabled is True
    assert configured.api_svc_enabled is True


async def test_build_clients_wires_the_ffmpeg_probe_into_the_fish_records(tmp_path: Path) -> None:
    """A missing ffmpeg must reach the record as the JS reason, not as "not wired"."""

    clients = build_clients(settings(ffmpeg_path="definitely-not-a-real-binary-xyz"))
    assert isinstance(clients.media, FfmpegClient)
    assert clients.probe == clients.media.probe_audio
    assert Clients(voice_svc=clients.voice_svc).probe is None

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"ID3audio", headers={"content-type": "audio/mpeg"})

    output = tmp_path / "line.mp3"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        record = await request_audio(
            endpoint="https://fish.test/v1/tts",
            api_key=FISH_KEY,
            model="s2.1-pro-free",
            request={"text": "줄."},
            output_path=str(output),
            client=http,
            probe=clients.probe,
        )

    assert record["probe"] == {"available": False, "reason": PROBE_BINARY_MISSING_REASON}
    assert record["probe"] != PROBE_NOT_WIRED


async def test_close_closes_every_owned_client() -> None:
    clients = build_clients(
        settings(api_svc_base_url="http://api-svc:8000", api_svc_admin_token=ADMIN_TOKEN)
    )
    await clients.close()  # nothing was opened yet: closing must stay a no-op


def test_startup_lines_match_the_legacy_boot_output() -> None:
    lines = startup_lines(settings())
    assert lines[0] == (logging.INFO, f"제품 API {DEFAULT_BASE}")
    assert (logging.WARNING, FISH_KEY_MISSING) in lines
    assert (logging.WARNING, VOICE_SVC_TOKEN_FALLBACK) in lines
    assert (logging.WARNING, API_SVC_MISSING) in lines

    quiet = startup_lines(
        settings(
            fish_audio_api_key=FISH_KEY,
            voice_svc_backoffice_token=BACKOFFICE_TOKEN,
            api_svc_base_url="http://api-svc:8000",
            api_svc_admin_token=ADMIN_TOKEN,
        )
    )
    assert quiet[1] == (logging.INFO, FISH_KEY_PRESENT)
    assert [line for level, line in quiet if level == logging.WARNING] == []


def test_secret_values_cover_every_new_credential() -> None:
    configured = settings(
        api_token="api-token-value",
        voice_svc_backoffice_token=BACKOFFICE_TOKEN,
        fish_audio_api_key=FISH_KEY,
        openai_api_key=OPENAI_KEY,
        api_svc_admin_token=ADMIN_TOKEN,
    )
    secrets = configured.secret_values()
    for value in (BACKOFFICE_TOKEN, FISH_KEY, OPENAI_KEY, ADMIN_TOKEN):
        assert value in secrets
    # Empty values are treated as unset and never end up in the redaction list.
    assert settings(fish_audio_api_key="").secret_values() == []


def test_secrets_stay_out_of_the_settings_repr() -> None:
    configured = settings(
        voice_svc_backoffice_token=BACKOFFICE_TOKEN,
        fish_audio_api_key=FISH_KEY,
        openai_api_key=OPENAI_KEY,
        api_svc_admin_token=ADMIN_TOKEN,
    )
    printed = repr(configured) + str(configured)
    for value in (BACKOFFICE_TOKEN, FISH_KEY, OPENAI_KEY, ADMIN_TOKEN):
        assert value not in printed


class SpyClients(Clients):
    closed: bool = False

    async def close(self) -> None:
        self.closed = True


def test_the_app_builds_clients_at_startup_and_closes_them() -> None:
    app = create_app(Settings(api_token="t"), storage=StubStorage())
    with TestClient(app) as client:
        assert isinstance(app.state.clients, Clients)
        assert isinstance(app.state.clients.voice_svc, VoiceSvcClient)
        # The health contract is unchanged: publisher and audition are still Task 3's.
        assert client.get("/api/v1/health", headers={"Authorization": "Bearer t"}).json() == {
            "status": "ok",
            "api": "v1",
            "auth": True,
            "storage": "stub",
            "voice_svc": None,
            "fish_key": False,
        }
    assert app.state.clients is None


def test_injected_clients_are_neither_replaced_nor_closed() -> None:
    injected = SpyClients(voice_svc=build_voice_svc_client(Settings()))
    app = create_app(Settings(api_token="t"), storage=StubStorage(), clients=injected)
    with TestClient(app):
        assert app.state.clients is injected
    assert app.state.clients is injected
    assert injected.closed is False


def test_missing_client_settings_do_not_break_startup(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.clients.components"):
        with TestClient(create_app(Settings(api_token="t"), storage=StubStorage())):
            pass
    messages = [record.getMessage() for record in caplog.records]
    assert FISH_KEY_MISSING in messages
    assert API_SVC_MISSING in messages

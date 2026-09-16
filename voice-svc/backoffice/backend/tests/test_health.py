from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

HEALTH = "/api/v1/health"


def test_health_needs_no_token_and_reports_unwired_components(
    make_client: Callable[..., TestClient],
) -> None:
    response = make_client().get(HEALTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert list(response.json()) == ["status", "api", "auth", "storage", "voice_svc", "fish_key"]
    assert response.json() == {
        "status": "ok",
        "api": "v1",
        "auth": True,
        "storage": None,
        "voice_svc": None,
        "fish_key": False,
    }


def test_health_ignores_a_wrong_token(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get(HEALTH, headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 200


def test_health_reports_auth_disabled(make_client: Callable[..., TestClient]) -> None:
    assert make_client(api_token=None).get(HEALTH).json()["auth"] is False


@pytest.mark.parametrize("fish_enabled", [True, False])
def test_health_reports_wired_components(
    make_client: Callable[..., TestClient], fish_enabled: bool
) -> None:
    def wire(app: FastAPI) -> None:
        app.state.catalog = SimpleNamespace(engine="pg")
        app.state.publisher = object()
        app.state.audition = SimpleNamespace(enabled=fish_enabled)

    body = make_client(configure=wire).get(HEALTH).json()

    assert body["storage"] == "pg"
    assert body["voice_svc"] == "wired"
    assert body["fish_key"] is fish_enabled


def test_non_get_health_is_behind_the_auth_gate(make_client: Callable[..., TestClient]) -> None:
    response = make_client().post(HEALTH)
    assert response.status_code == 401

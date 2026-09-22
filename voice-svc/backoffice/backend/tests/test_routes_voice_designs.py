"""Voice design routes — HTTP adaptation only; the rules are tested on the service."""

from typing import Any

from app.api.deps import VOICE_DESIGN_UNAVAILABLE
from app.api.errors import ApiError
from tests.conftest import AUTH_HEADER
from tests.route_fakes import CallLog, Stub, route_client

DESIGNS = "/api/v1/voice-designs"
DESIGN_ID = "eeeeeeee-5555-4555-8555-555555555555"
ROW = {"id": DESIGN_ID, "status": "open", "rounds": 1, "candidates": []}


def client(**methods: Any) -> tuple[Any, CallLog]:
    log = CallLog()
    return route_client(voice_design=Stub(log, "design", **methods)), log


def test_start_is_201_with_the_session() -> None:
    c, log = client(start=ROW)
    response = c.post(DESIGNS, json={"instruction": "밝은 목소리"}, headers=AUTH_HEADER)
    assert (response.status_code, response.json()) == (201, {"design": ROW})
    assert log.args("design.start") == ({"instruction": "밝은 목소리"},)


def test_list_passes_the_filters() -> None:
    c, log = client(list=[ROW])
    response = c.get(DESIGNS, params={"voice_id": "v", "status": "open"}, headers=AUTH_HEADER)
    assert response.json() == {"designs": [ROW]}
    assert log.calls[0].kwargs == {"voice_id": "v", "status": "open"}


def test_rounds_clone_and_discard_reach_the_service() -> None:
    c, log = client(
        add_round=ROW, clone={"design": ROW, "voice_id": "v", "baseline": {}}, discard=ROW
    )
    assert c.post(f"{DESIGNS}/{DESIGN_ID}/rounds", headers=AUTH_HEADER).status_code == 200
    assert (
        c.post(
            f"{DESIGNS}/{DESIGN_ID}/clone", json={"round": 1, "index": 0}, headers=AUTH_HEADER
        ).status_code
        == 201
    )
    assert c.post(f"{DESIGNS}/{DESIGN_ID}/discard", headers=AUTH_HEADER).status_code == 200
    assert log.names == ["design.add_round", "design.clone", "design.discard"]


def test_service_errors_keep_their_status() -> None:
    c, _ = client(start=ApiError(503, "FISH_AUDIO_API_KEY 가 없어 목소리를 디자인할 수 없습니다."))
    response = c.post(DESIGNS, json={"instruction": "x"}, headers=AUTH_HEADER)
    assert response.status_code == 503


def test_the_face_needs_the_token_and_wiring() -> None:
    c, log = client(get=ROW)
    assert c.get(f"{DESIGNS}/{DESIGN_ID}").status_code == 401
    assert log.names == []
    unwired = route_client().get(DESIGNS, headers=AUTH_HEADER)
    assert (unwired.status_code, unwired.json()["error"]) == (501, VOICE_DESIGN_UNAVAILABLE)

"""The twelve runner- and lab-only endpoints that do not survive the port.

They disappear because the worker, the pipeline and the evaluation commands live in this codebase
now and use the repositories directly, so the HTTP protocol between them is gone. What matters
for callers is that these paths behave like any unknown path: 401 without a token (the gate
answers before routing) and ``404 {"error": "not found"}`` with one — never a 405, never a 500,
and never a call into storage.

Removed here, listed in the plan: ``POST /generation-jobs/claim``,
``PUT /generation-jobs/:id/state``, ``PUT /generation-jobs/:id/assets/:name``,
``POST /voices/:id/emotion-models/bulk``, ``PUT /runs/:id``, the call and call-audio writes,
``PUT /runs/:id/outputs/:name``, ``PUT /runs/:id/blind-mappings``,
``PUT /runs/:id/scores/speaker``, ``PUT /runs/:id/scores/prosody`` and ``GET /runs/:id/export``.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH_HEADER
from tests.route_fakes import JOB_ID, MODEL_ID, RUN_ID, VOICE_ID, CallLog, Stub, route_client

RUNS = "/api/v1/runs"
JOBS = "/api/v1/generation-jobs"
VOICES = "/api/v1/voices"

# (method, path) for every endpoint the port drops.
REMOVED = [
    ("post", f"{JOBS}/claim"),
    ("put", f"{JOBS}/{JOB_ID}/state"),
    ("put", f"{JOBS}/{JOB_ID}/assets/design-round-1-cand-0.wav"),
    ("post", f"{VOICES}/{VOICE_ID}/emotion-models/bulk"),
    ("put", f"{RUNS}/{RUN_ID}"),
    ("put", f"{RUNS}/{RUN_ID}/calls/1/A/0"),
    ("put", f"{RUNS}/{RUN_ID}/calls/1/A/0/audio"),
    ("put", f"{RUNS}/{RUN_ID}/outputs/A-01.mp3"),
    ("put", f"{RUNS}/{RUN_ID}/blind-mappings"),
    ("put", f"{RUNS}/{RUN_ID}/scores/speaker"),
    ("put", f"{RUNS}/{RUN_ID}/scores/prosody"),
    ("get", f"{RUNS}/{RUN_ID}/export"),
]

# Names no route may reach: the repositories still have these methods for the worker and the CLI.
FORBIDDEN = {
    "runs": ["upsert_run", "upsert_call", "save_call_audio", "save_output", "save_blind_mappings",
             "save_speaker_scores", "save_prosody_segments", "export_run", "get_calls",
             "get_outputs"],
    "jobs": ["claim_job", "save_job_state", "save_job_asset"],
    "ledger": ["register_candidates"],
}


def fully_wired() -> tuple[TestClient, CallLog]:
    """Every collaborator present, so a 404 cannot be an accident of missing wiring."""

    log = CallLog()
    unreachable: dict[str, Any] = {"__unreachable__": None}
    runs = Stub(log, "runs", **dict.fromkeys(FORBIDDEN["runs"] + ["get_run", "get_lines"], {}))
    jobs = Stub(log, "jobs", **dict.fromkeys(FORBIDDEN["jobs"] + ["get_job"], {}))
    ledger = Stub(log, "ledger", **dict.fromkeys(FORBIDDEN["ledger"] + ["get_voice"], {}))
    objects = Stub(log, "objects", **unreachable)
    return (
        route_client(
            runs=runs,
            generation_jobs=jobs,
            voice_ledger=ledger,
            objects=objects,
            publisher=Stub(log, "publisher", publish={}),
            audition=Stub(log, "audition", speak={}),
        ),
        log,
    )


@pytest.mark.parametrize(("method", "path"), REMOVED)
def test_a_removed_endpoint_is_404_with_a_token(method: str, path: str) -> None:
    client, log = fully_wired()
    response = getattr(client, method)(path, headers=AUTH_HEADER)

    assert response.status_code == 404
    assert response.json() == {"error": "not found"}
    assert log.calls == []


@pytest.mark.parametrize(("method", "path"), REMOVED)
def test_a_removed_endpoint_is_401_without_a_token(method: str, path: str) -> None:
    client, log = fully_wired()
    response = getattr(client, method)(path)

    # The gate refuses before routing, so a caller cannot map the surface without the token.
    assert response.status_code == 401
    assert response.json() == {"error": "invalid or missing token"}
    assert log.calls == []


@pytest.mark.parametrize(
    "path",
    [f"{RUNS}/{RUN_ID}/calls", f"{RUNS}/{RUN_ID}/없는섹션", f"{JOBS}/{JOB_ID}/runner",
     f"/api/v1/voice-emotion-models/{MODEL_ID}/bulk"],
)
def test_neighbouring_unknown_paths_stay_404(path: str) -> None:
    client, log = fully_wired()
    response = client.get(path, headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": "not found"}
    assert log.calls == []


def test_a_known_path_with_the_wrong_method_is_404_not_405() -> None:
    client, _ = fully_wired()
    # The legacy router matched method and path together; a method miss was a plain 404.
    assert client.delete(f"{RUNS}/{RUN_ID}", headers=AUTH_HEADER).status_code == 404
    assert client.post(f"{RUNS}/{RUN_ID}/blind", headers=AUTH_HEADER).status_code == 404
    assert client.get(f"{VOICES}/{VOICE_ID}/retire", headers=AUTH_HEADER).status_code == 404

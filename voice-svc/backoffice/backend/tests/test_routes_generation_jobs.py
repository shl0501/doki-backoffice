"""``/generation-jobs`` routes: the mailbox the browser writes to and reads.

Covers the ``runCatalog.js`` bindings ``listGenerationJobs``, ``getGenerationJob``,
``enqueueGenerationJob`` and ``cancelGenerationJob``, including the ledger check the legacy
router ran before inserting a job.
"""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.routes.generation_jobs import JOB_NOT_FOUND
from app.services.generation_jobs import (
    BASELINE_VERSION_ID_REQUIRED,
    CONFIG_SET_REQUIRED,
    NOT_IN_LEDGER,
    VOICE_ID_REQUIRED,
)
from tests.conftest import AUTH_HEADER
from tests.route_fakes import BASELINE_ID, JOB_ID, VOICE_ID, CallLog, Stub, route_client

JOBS = "/api/v1/generation-jobs"
CREATED_AT = dt.datetime(2026, 8, 19, 10, 10, 10, tzinfo=dt.UTC)

JOB = {
    "id": JOB_ID,
    "status": "running",
    "config_set": "1-ai",
    "flags": {"resume": None, "auto_select": True},
    "run_id": "20260819-101010",
    "runner_id": "workstation-1",
    "cancel_requested": False,
    "snapshot": {"state": {"stage": "calibration"}, "budget_caps": {"tts_calls": 10}},
    "note": None,
    "created_at": CREATED_AT,
    "claimed_at": None,
    "updated_at": CREATED_AT,
    "finished_at": None,
}

ENQUEUE = {
    "config_set": "1-ai",
    "voice_id": VOICE_ID,
    "baseline_version_id": BASELINE_ID,
    "flags": None,
}

DEFAULTS: dict[str, Any] = {
    "list_jobs": {"jobs": [JOB], "runners": [{"id": "workstation-1", "config_sets": ["1-ai"]}]},
    "get_job": JOB,
    "enqueue_job": {"job_id": JOB_ID, "enqueued": True},
    "cancel_job": {"cancelled": True, "status": "cancelled"},
}


def jobs_client(
    *, ledger: Any = "wired", **overrides: Any
) -> tuple[TestClient, CallLog]:
    log = CallLog()
    repo = Stub(log, "jobs", **{**DEFAULTS, **overrides})
    voice_ledger = (
        Stub(log, "ledger", get_baseline={"id": BASELINE_ID}) if ledger == "wired" else ledger
    )
    return route_client(generation_jobs=repo, voice_ledger=voice_ledger), log


# ── list and read ────────────────────────────────────────────────────────────


def test_list_returns_jobs_and_runners_unwrapped() -> None:
    client, log = jobs_client()
    body = client.get(JOBS, headers=AUTH_HEADER).json()

    assert list(body) == ["jobs", "runners"]
    assert body["jobs"][0]["created_at"] == "2026-08-19T10:10:10.000Z"
    assert log.calls[0].kwargs == {"limit": 50}


@pytest.mark.parametrize(("query", "limit"), [("?limit=5", 5), ("?limit=nope", 50), ("", 50)])
def test_list_parses_the_limit_like_number(query: str, limit: int) -> None:
    client, log = jobs_client()
    client.get(f"{JOBS}{query}", headers=AUTH_HEADER)
    assert log.calls[0].kwargs == {"limit": limit}


def test_one_job_is_wrapped_and_keeps_every_column() -> None:
    client, _ = jobs_client()
    body = client.get(f"{JOBS}/{JOB_ID}", headers=AUTH_HEADER).json()

    assert list(body) == ["job"]
    assert body["job"]["snapshot"] == JOB["snapshot"]
    assert body["job"]["claimed_at"] is None


def test_an_unknown_job_is_404() -> None:
    client, _ = jobs_client(get_job=None)
    response = client.get(f"{JOBS}/{JOB_ID}", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": JOB_NOT_FOUND}


def test_a_job_id_outside_the_legacy_pattern_is_a_plain_404() -> None:
    client, log = jobs_client()
    response = client.get(f"{JOBS}/한글잡", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": "not found"}
    assert log.calls == []


# ── enqueue ──────────────────────────────────────────────────────────────────


def test_enqueue_checks_the_ledger_then_inserts() -> None:
    client, log = jobs_client()
    response = client.put(f"{JOBS}/{JOB_ID}", json=ENQUEUE, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json() == {"job_id": JOB_ID, "enqueued": True}
    assert log.names == ["ledger.get_baseline", "jobs.enqueue_job"]
    assert log.args("ledger.get_baseline") == (VOICE_ID, BASELINE_ID)
    assert log.args("jobs.enqueue_job")[1] == {**ENQUEUE, "review": None}


def test_a_repeated_enqueue_reports_enqueued_false() -> None:
    client, _ = jobs_client(enqueue_job={"job_id": JOB_ID, "enqueued": False})
    body = client.put(f"{JOBS}/{JOB_ID}", json=ENQUEUE, headers=AUTH_HEADER).json()
    assert body == {"job_id": JOB_ID, "enqueued": False}


def test_flags_and_review_are_passed_through_uninterpreted() -> None:
    client, log = jobs_client()
    review = {"decisions": {"sad": {"approved": ["sad-s0-a0"], "rejected": [], "resample": 0}}}
    flags = {"resume": "20260819-101010", "select_candidate": 2}
    client.put(
        f"{JOBS}/{JOB_ID}",
        json={**ENQUEUE, "flags": flags, "review": review},
        headers=AUTH_HEADER,
    )
    body = log.args("jobs.enqueue_job")[1]
    assert (body["flags"], body["review"]) == (flags, review)


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        ("config_set", CONFIG_SET_REQUIRED),
        ("voice_id", VOICE_ID_REQUIRED),
        ("baseline_version_id", BASELINE_VERSION_ID_REQUIRED),
    ],
)
def test_enqueue_names_the_missing_field(missing: str, message: str) -> None:
    client, log = jobs_client()
    body = {key: value for key, value in ENQUEUE.items() if key != missing}
    response = client.put(f"{JOBS}/{JOB_ID}", json=body, headers=AUTH_HEADER)

    assert response.status_code == 400
    assert response.json() == {"error": message}
    assert log.calls == []


def test_a_voice_or_baseline_outside_the_ledger_is_400_and_inserts_nothing() -> None:
    client, log = jobs_client(ledger=Stub(CallLog(), "ledger", get_baseline=None))
    response = client.put(f"{JOBS}/{JOB_ID}", json=ENQUEUE, headers=AUTH_HEADER)

    assert response.status_code == 400
    assert response.json() == {"error": NOT_IN_LEDGER}
    assert not log.called("jobs.enqueue_job")


def test_without_a_ledger_the_existence_check_is_skipped() -> None:
    client, log = jobs_client(ledger=None)
    response = client.put(f"{JOBS}/{JOB_ID}", json=ENQUEUE, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert log.names == ["jobs.enqueue_job"]


# ── cancel ───────────────────────────────────────────────────────────────────


def test_cancel_returns_the_resulting_status() -> None:
    client, log = jobs_client(cancel_job={"cancelled": True, "status": "running"})
    response = client.post(f"{JOBS}/{JOB_ID}/cancel", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json() == {"cancelled": True, "status": "running"}
    assert log.args("jobs.cancel_job") == (JOB_ID,)


def test_cancelling_an_unknown_job_is_404() -> None:
    client, _ = jobs_client(cancel_job={"cancelled": False, "status": None})
    response = client.post(f"{JOBS}/{JOB_ID}/cancel", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": JOB_NOT_FOUND}


# ── gate ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", JOBS), ("get", f"{JOBS}/{JOB_ID}"), ("put", f"{JOBS}/{JOB_ID}"),
     ("post", f"{JOBS}/{JOB_ID}/cancel")],
)
def test_every_job_route_is_behind_the_token(method: str, path: str) -> None:
    client, log = jobs_client()
    assert getattr(client, method)(path).status_code == 401
    assert log.calls == []


def test_generation_profiles_are_listed_behind_the_token() -> None:
    client = route_client()
    assert client.get("/api/v1/generation-profiles").status_code == 401
    response = client.get("/api/v1/generation-profiles", headers=AUTH_HEADER)
    profiles = response.json()["profiles"]
    assert response.status_code == 200
    assert profiles[0]["name"] == "standard" and profiles[0]["new_jobs"] is True

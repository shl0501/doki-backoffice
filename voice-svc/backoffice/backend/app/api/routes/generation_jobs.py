"""Generation job mailbox: enqueue, list, read and cancel.

Port of the job half of ``http/v1/routes.mjs`` minus the runner protocol — ``POST …/claim``,
``PUT …/:id/state`` and ``PUT …/:id/assets/:name`` are gone, because the worker runs in this
codebase now and talks to the repositories directly. What the browser uses is unchanged.

Contract: ``backoffice/backend/docs/contract/v1.md`` §생성 잡.
"""

from typing import Any

from fastapi import APIRouter, Request, Response

from app.api.deps import generation_jobs_repository, optional_voice_ledger
from app.api.errors import NOT_FOUND, ApiError
from app.api.paths import API_PREFIX, is_word_id
from app.api.wire import first_query, js_limit, js_response, read_body
from app.resources import generation_profiles
from app.services.generation_jobs import enqueue_job

router = APIRouter()

JOB_NOT_FOUND = "generation job not found"


def job_id_or_404(job_id: str) -> str:
    # `([\w-]+)` in the legacy route: any other id never matched, so it was a plain 404.
    if not is_word_id(job_id):
        raise ApiError(404, NOT_FOUND)
    return job_id


@router.get(f"{API_PREFIX}/generation-profiles")
async def list_generation_profiles(request: Request) -> Response:
    """The config sets as profiles (label, description, whether a new job may use it).

    Which of them a job can actually run on is still the runners' heartbeat (``config_sets``).
    """

    return js_response({"profiles": generation_profiles()})


@router.get(f"{API_PREFIX}/generation-jobs")
async def list_generation_jobs(request: Request) -> Response:
    """Jobs (no ``review``, no ``snapshot.log_tail``) plus the runner heartbeats."""

    repo = generation_jobs_repository(request)
    limit = js_limit(first_query(request, "limit"))
    return js_response(await repo.list_jobs(limit=limit))


@router.get(f"{API_PREFIX}/generation-jobs/{{job_id}}")
async def get_generation_job(request: Request, job_id: str) -> Response:
    repo = generation_jobs_repository(request)
    job = await repo.get_job(job_id_or_404(job_id))
    if not job:
        raise ApiError(404, JOB_NOT_FOUND)
    return js_response({"job": job})


@router.put(f"{API_PREFIX}/generation-jobs/{{job_id}}")
async def enqueue_generation_job(request: Request, job_id: str) -> Response:
    """``:id`` is a UUID the browser made, so a retried enqueue is ``enqueued: false``."""

    repo = generation_jobs_repository(request)
    body: Any = await read_body(request)
    result = await enqueue_job(repo, optional_voice_ledger(request), job_id_or_404(job_id), body)
    return js_response(result)


@router.post(f"{API_PREFIX}/generation-jobs/{{job_id}}/cancel")
async def cancel_generation_job(request: Request, job_id: str) -> Response:
    """A queued, awaiting_user or needs_attention job ends here (no runner holds it); a
    running one folds at its next checkpoint."""

    repo = generation_jobs_repository(request)
    result = await repo.cancel_job(job_id_or_404(job_id))
    if not result["cancelled"]:
        raise ApiError(404, JOB_NOT_FOUND)
    return js_response(result)

"""Run catalog reads plus the two writes this face keeps (evaluation, Studio session).

Port of the run half of ``http/v1/routes.mjs``. The writes the runner and Voice Lab used
(``PUT /runs/:id``, calls, call audio, outputs, blind mappings, speaker/prosody scores and
``GET /runs/:id/export``) are gone with the runner HTTP protocol: those callers now use the
repositories directly. An unknown path under ``/api/v1/`` stays 401 without a token and
``404 {"error": "not found"}`` with one.

Contract: ``backoffice/backend/docs/contract/v1.md``.
"""

from typing import Any

from fastapi import APIRouter, Request, Response

from app.api.deps import runs_repository
from app.api.errors import NOT_FOUND, ApiError
from app.api.paths import API_PREFIX, is_word_id
from app.api.wire import first_query, js_limit, js_response, read_body
from app.domain.js_values import obj_get

router = APIRouter()

RUN_NOT_FOUND = "run not found"
ANSWER_KEY_NOT_FOUND = "answer key not found"
ROWS_REQUIRED = "rows 배열이 필요합니다."
SUMMARY_REQUIRED = "summary가 필요합니다."
ANSWER_KEY_WARNING = "Open only after blind evaluation."

def run_id_or_404(run_id: str) -> str:
    """A run id outside `[\\w-]+` never matched the legacy route: a plain 404, not "run not
    found"."""

    if not is_word_id(run_id):
        raise ApiError(404, NOT_FOUND)
    return run_id


@router.get(f"{API_PREFIX}/runs")
async def list_runs(request: Request) -> Response:
    repo = runs_repository(request)
    kind = first_query(request, "kind")
    limit = js_limit(first_query(request, "limit"))
    return js_response({"runs": await repo.list_runs(kind=kind, limit=limit)})


@router.get(f"{API_PREFIX}/runs/{{run_id}}")
async def get_run(request: Request, run_id: str) -> Response:
    repo = runs_repository(request)
    run = await repo.get_run(run_id_or_404(run_id))
    if not run:
        raise ApiError(404, RUN_NOT_FOUND)
    # Lines are read only once the run is known to exist, like the legacy handler.
    return js_response({"run": run, "lines": await repo.get_lines(run_id)})


@router.get(f"{API_PREFIX}/runs/{{run_id}}/blind")
async def get_blind(request: Request, run_id: str) -> Response:
    """Evaluator clips — no ``condition``, no ``profile_id`` (the ``runs_blind`` view)."""

    repo = runs_repository(request)
    return js_response({"clips": await repo.get_blind(run_id_or_404(run_id))})


@router.get(f"{API_PREFIX}/runs/{{run_id}}/answer-key")
async def get_answer_key(request: Request, run_id: str) -> Response:
    repo = runs_repository(request)
    mappings = await repo.get_answer_key(run_id_or_404(run_id))
    if not mappings:
        raise ApiError(404, ANSWER_KEY_NOT_FOUND)
    return js_response({"mappings": mappings, "warning": ANSWER_KEY_WARNING})


@router.get(f"{API_PREFIX}/runs/{{run_id}}/scores")
async def get_scores(request: Request, run_id: str) -> Response:
    """The one response on this face that is not wrapped: ``{speaker, prosody}`` as stored."""

    repo = runs_repository(request)
    return js_response(await repo.get_scores(run_id_or_404(run_id)))


@router.post(f"{API_PREFIX}/runs/{{run_id}}/evaluation")
async def save_evaluation(request: Request, run_id: str) -> Response:
    repo = runs_repository(request)
    body: Any = await read_body(request)
    rows = obj_get(body, "rows")
    if not isinstance(rows, list) or not rows:
        raise ApiError(400, ROWS_REQUIRED)
    await repo.save_evaluations(run_id_or_404(run_id), rows)
    return js_response({"saved": len(rows)})


@router.put(f"{API_PREFIX}/runs/{{run_id}}/studio-session")
async def save_studio_session(request: Request, run_id: str) -> Response:
    """Inbound from the product API: the Studio session summary for a realtime run."""

    repo = runs_repository(request)
    body: Any = await read_body(request)
    summary = obj_get(body, "summary")
    if not summary:
        raise ApiError(400, SUMMARY_REQUIRED)
    return js_response(await repo.save_studio_session(run_id_or_404(run_id), summary))

"""Emotion script lines — the per-language pools the generation pipeline reads (Stage 3).

One table, one screen: emotion lines (tagged or plain) and the shared validation lines, per
language. Rules live in ``app.services.emotion_scripts``; this module only adapts HTTP.

Contract: ``backoffice/backend/docs/contract/v1.md`` §감정 대본.
"""

from fastapi import APIRouter, Request, Response

from app.api.deps import emotion_scripts
from app.api.paths import API_PREFIX
from app.api.wire import first_query, js_response, read_body
from app.services import emotion_scripts as service

router = APIRouter()

SCRIPTS = f"{API_PREFIX}/emotion-scripts"


@router.get(f"{SCRIPTS}/catalog")
async def get_catalog(request: Request) -> Response:
    """Languages with line counts, the seven axes, the cue allowlist and the length rules."""

    return js_response(await service.catalog(emotion_scripts(request)))


@router.get(SCRIPTS)
async def list_lines(request: Request) -> Response:
    lines = await service.list_lines(emotion_scripts(request), first_query(request, "language"))
    return js_response({"lines": lines})


@router.post(SCRIPTS, status_code=201)
async def create_line(request: Request) -> Response:
    result = await service.create_line(emotion_scripts(request), await read_body(request))
    return js_response(result, status=201)


@router.patch(f"{SCRIPTS}/{{line_id}}")
async def update_line(request: Request, line_id: str) -> Response:
    result = await service.update_line(emotion_scripts(request), line_id, await read_body(request))
    return js_response(result)


@router.delete(f"{SCRIPTS}/{{line_id}}", status_code=204)
async def delete_line(request: Request, line_id: str) -> Response:
    await service.delete_line(emotion_scripts(request), line_id)
    return Response(status_code=204)

"""Voice design sessions — describe a voice, hear candidates, clone one into a baseline.

Three of these paths are billed (Fish voice-design ×2, clone ×1) and answer 503 without
``FISH_AUDIO_API_KEY`` before calling anything. Candidate audio plays through ``GET /objects``.
Rules live in ``app.services.voice_design``; this module only adapts HTTP to them.

Contract: ``backoffice/backend/docs/contract/v1.md`` §목소리 디자인.
"""

from fastapi import APIRouter, Request, Response

from app.api.deps import voice_design
from app.api.paths import API_PREFIX
from app.api.wire import first_query, js_response, read_body

router = APIRouter()

DESIGNS = f"{API_PREFIX}/voice-designs"


@router.post(DESIGNS, status_code=201)
async def start_design(request: Request) -> Response:
    """Open a session and run round 1 (billed)."""

    design = await voice_design(request).start(await read_body(request))
    return js_response({"design": design}, status=201)


@router.get(DESIGNS)
async def list_designs(request: Request) -> Response:
    designs = await voice_design(request).list(
        voice_id=first_query(request, "voice_id"), status=first_query(request, "status")
    )
    return js_response({"designs": designs})


@router.get(f"{DESIGNS}/{{design_id}}")
async def get_design(request: Request, design_id: str) -> Response:
    return js_response({"design": await voice_design(request).get(design_id)})


@router.post(f"{DESIGNS}/{{design_id}}/rounds")
async def add_round(request: Request, design_id: str) -> Response:
    """Another round with the next seed (billed), up to the session cap."""

    design = await voice_design(request).add_round(design_id, await read_body(request))
    return js_response({"design": design})


@router.post(f"{DESIGNS}/{{design_id}}/clone", status_code=201)
async def clone_candidate(request: Request, design_id: str) -> Response:
    """Clone the chosen candidate (billed) and register it as a baseline."""

    result = await voice_design(request).clone(design_id, await read_body(request))
    return js_response(result, status=201)


@router.post(f"{DESIGNS}/{{design_id}}/discard")
async def discard_design(request: Request, design_id: str) -> Response:
    return js_response({"design": await voice_design(request).discard(design_id)})

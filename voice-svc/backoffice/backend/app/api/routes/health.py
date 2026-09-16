"""``GET /api/v1/health`` — no token needed (the request gate lets it through first)."""

from typing import Any

from fastapi import APIRouter, Request

from app.api.paths import API_VERSION, HEALTH_PATH

router = APIRouter()


@router.get(HEALTH_PATH)
async def health(request: Request) -> dict[str, Any]:
    state = request.app.state
    catalog = getattr(state, "catalog", None)
    publisher = getattr(state, "publisher", None)
    audition = getattr(state, "audition", None)
    return {
        "status": "ok",
        "api": API_VERSION,
        "auth": state.auth.enabled,
        # Storage engine name of the wired catalog ("pg"); null until a catalog is assembled.
        "storage": catalog.engine if catalog is not None else None,
        "voice_svc": "wired" if publisher is not None else None,
        "fish_key": bool(getattr(audition, "enabled", False)),
    }

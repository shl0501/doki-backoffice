"""공장 넣기 API(`/api/v1/factory-import`). 토큰 하나로 인증하고, 승인 단계 없이 바로 쓴다."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query

from app.config import get_settings
from app.services.factory_import import service

MIN_TOKEN_LENGTH = 32


def require_token(x_factory_import_token: str | None = Header(default=None)) -> None:
    expected = get_settings().factory_import_token.strip()
    if len(expected) < MIN_TOKEN_LENGTH:
        raise HTTPException(503, {"code": "FACTORY_IMPORT_DISABLED", "message": "넣기 서비스 토큰이 설정되지 않았어요"})
    if not x_factory_import_token or not hmac.compare_digest(x_factory_import_token.strip(), expected):
        raise HTTPException(401, {"code": "FACTORY_IMPORT_UNAUTHORIZED", "message": "토큰이 맞지 않아요"})


router = APIRouter(prefix="/api/v1/factory-import", dependencies=[Depends(require_token)])


@router.get("/state")
async def get_state(
    character_uid: str = Query(alias="characterUid"),
    handle: str = Query(),
    tables: str = Query(default=""),
) -> dict[str, Any]:
    names = [t.strip() for t in tables.split(",") if t.strip()]
    return await service.state(character_uid, handle, names)


@router.post("/reservations")
async def post_reservations(body: dict[str, Any] = Body()) -> dict[str, Any]:
    return {"ids": await service.reserve(dict(body.get("counts") or {}))}


@router.post("/uploads")
async def post_uploads(body: dict[str, Any] = Body()) -> dict[str, Any]:
    cid = body.get("characterId")
    if not isinstance(cid, int):
        raise HTTPException(422, {"code": "FACTORY_IMPORT_INVALID", "message": "characterId 가 필요해요"})
    return {"files": await service.uploads(cid, list(body.get("files") or []))}


@router.post("/characters")
async def post_character(body: dict[str, Any] = Body()) -> dict[str, Any]:
    return await service.import_character(body)


@router.get("/characters")
async def get_characters() -> dict[str, Any]:
    return {"characters": await service.list_imported()}


@router.delete("/characters/{character_id}")
async def delete_character(character_id: int) -> dict[str, Any]:
    return await service.remove_character(character_id)

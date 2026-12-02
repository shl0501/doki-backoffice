"""api DB·chat 콘텐츠 DB 엔진. 시험은 `use_engines` 로 바꾼다."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings
from app.services.factory_import.errors import Unavailable

_engines: dict[str, AsyncEngine] = {}


def use_engines(api: AsyncEngine | None, chat: AsyncEngine | None) -> None:
    _engines.clear()
    if api is not None:
        _engines["api"] = api
    if chat is not None:
        _engines["chat"] = chat


def api_engine() -> AsyncEngine:
    if "api" not in _engines:
        _engines["api"] = create_async_engine(
            get_settings().database_url, pool_pre_ping=True, hide_parameters=True,
            pool_size=1, max_overflow=2,
        )
    return _engines["api"]


def chat_engine() -> AsyncEngine:
    if "chat" not in _engines:
        s = get_settings()
        if not (s.chat_db_host and s.chat_db_content_user):
            raise Unavailable("chat 콘텐츠 DB 접속 설정이 없어요(CHAT_DB_HOST·CHAT_DB_CONTENT_USER)")
        _engines["chat"] = create_async_engine(
            s.chat_content_database_url, pool_pre_ping=True, hide_parameters=True,
            pool_size=1, max_overflow=2,
        )
    return _engines["chat"]


async def dispose() -> None:
    for engine in list(_engines.values()):
        await engine.dispose()
    _engines.clear()

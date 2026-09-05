"""Separate Admin and immutable Content database pools."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import Settings


@dataclass(frozen=True, slots=True)
class DatabaseEngines:
    admin: AsyncEngine
    content: AsyncEngine

    async def dispose(self) -> None:
        await self.content.dispose()
        await self.admin.dispose()


def create_database_engines(settings: Settings) -> DatabaseEngines:
    return DatabaseEngines(
        admin=create_async_engine(settings.admin_database_url, pool_pre_ping=True),
        content=create_async_engine(settings.content_database_url, pool_pre_ping=True),
    )


__all__ = ["DatabaseEngines", "create_database_engines"]

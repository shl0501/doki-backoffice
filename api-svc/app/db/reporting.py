"""Separate database pool for dashboard reads."""

from collections.abc import AsyncGenerator

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

settings = get_settings()
reporting_ready = settings.debug or bool(
    settings.reporting_postgres_user and settings.reporting_postgres_password
)
reporting_engine = (
    create_async_engine(
        settings.reporting_database_url,
        echo=settings.debug,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=4,
        connect_args={
            "server_settings": {
                "default_transaction_read_only": "on",
                "statement_timeout": "5000",
            }
        },
    )
    if reporting_ready
    else None
)
ReportingSessionLocal = (
    async_sessionmaker(reporting_engine, class_=AsyncSession, expire_on_commit=False)
    if reporting_engine is not None
    else None
)


async def get_reporting_db() -> AsyncGenerator[AsyncSession, None]:
    if ReportingSessionLocal is None:
        raise HTTPException(status_code=503, detail="대시보드 DB 조회 계정이 설정되지 않았습니다.")
    async with ReportingSessionLocal() as session:
        yield session

"""Small, read-only pool for the chat runtime database."""

from collections.abc import AsyncGenerator

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

settings = get_settings()
chat_reporting_ready = bool(
    settings.chat_db_host and settings.chat_db_reader_user and settings.chat_db_reader_password
)
chat_reporting_engine = (
    create_async_engine(
        settings.chat_reporting_database_url,
        hide_parameters=True,
        pool_size=2,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={
            "server_settings": {
                "default_transaction_read_only": "on",
                "statement_timeout": "3000",
            }
        },
    )
    if chat_reporting_ready
    else None
)
ChatReportingSessionLocal = (
    async_sessionmaker(chat_reporting_engine, class_=AsyncSession, expire_on_commit=False)
    if chat_reporting_engine is not None
    else None
)


async def get_chat_reporting_db() -> AsyncGenerator[AsyncSession, None]:
    if ChatReportingSessionLocal is None:
        raise HTTPException(status_code=503, detail="통화 대화 조회 계정이 설정되지 않았습니다.")
    async with ChatReportingSessionLocal() as session:
        yield session

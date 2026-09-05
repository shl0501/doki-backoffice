"""Disposable real api-svc server used by the control-plane acceptance harness.

Only persistence is substituted: production route and service code use a file-backed
SQLite database so no platform database or activation endpoint can be reached.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--chat-svc-base-url", required=True)
    parser.add_argument("--chat-svc-token", required=True)
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    sys.path.insert(0, str(Path(__file__).parents[1]))
    os.environ.update(
        {
            "ADMIN_PASSWORD": "acceptance-platform-password",
            "ALLOWED_HOSTS": "",
            "CHAT_SVC_BASE_URL": args.chat_svc_base_url,
            "CHAT_SVC_INTERNAL_TOKEN": args.chat_svc_token,
            "CHAT_SVC_TIMEOUT_SECONDS": "10",
            "DEBUG": "true",
            "JWT_SECRET": "acceptance-platform-jwt-secret-000000000000",
        }
    )

    import uvicorn
    from sqlalchemy import BigInteger
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlalchemy.ext.compiler import compiles

    @compiles(BigInteger, "sqlite")
    def _sqlite_bigint_as_integer(_element, _compiler, **_kwargs):
        return "INTEGER"

    import app.models
    from app.db.base import Base
    from app.db.session import get_db
    from app.main import app

    engine = create_async_engine(f"sqlite+aiosqlite:///{args.database}")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def prepare() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def database_session():
        async with factory() as session:
            yield session

    asyncio.run(prepare())
    app.dependency_overrides[get_db] = database_session
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

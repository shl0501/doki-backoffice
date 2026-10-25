"""Deployment gate for the isolated dashboard service."""

import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.db.reporting import reporting_engine


CHECKS = (
    "SELECT created_at, status FROM member LIMIT 0",
    "SELECT started_at, mission_cleared FROM video_chatting LIMIT 0",
    "SELECT created_at FROM chatting_history LIMIT 0",
    "SELECT applied_at, outcome FROM member_stage_settlement LIMIT 0",
    "SELECT status, approved_at, currency, amount FROM payment LIMIT 0",
    "SELECT created_at, transaction_type FROM credit_history LIMIT 0",
    "SELECT created_at FROM member_feedback LIMIT 0",
)


async def check() -> None:
    settings = get_settings()
    if settings.debug or not settings.admin_password or not settings.allowed_host_list:
        raise RuntimeError("Dashboard production security settings are incomplete")
    if not settings.reporting_postgres_user or not settings.reporting_postgres_password:
        raise RuntimeError("Dashboard read-only DB credentials are missing")
    if reporting_engine is None:
        raise RuntimeError("Dashboard reporting engine is unavailable")
    try:
        async with reporting_engine.connect() as connection:
            read_only = (await connection.execute(text("SHOW default_transaction_read_only"))).scalar_one()
            if read_only != "on":
                raise RuntimeError("Dashboard DB session is not read-only")
            for sql in CHECKS:
                await connection.execute(text(sql))
    finally:
        await reporting_engine.dispose()
    print("dashboard check passed")


if __name__ == "__main__":
    asyncio.run(check())

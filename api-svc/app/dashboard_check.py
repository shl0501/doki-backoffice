"""Deployment gate for the isolated dashboard service."""

import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.db.reporting import reporting_engine
from app.db.chat_reporting import chat_reporting_engine


CHECKS = (
    "SELECT created_at, status FROM member LIMIT 0",
    "SELECT started_at, mission_cleared FROM video_chatting LIMIT 0",
    "SELECT created_at FROM chatting_history LIMIT 0",
    "SELECT applied_at, outcome FROM member_stage_settlement LIMIT 0",
    "SELECT status, approved_at, currency, amount FROM payment LIMIT 0",
    "SELECT created_at, transaction_type FROM credit_history LIMIT 0",
    "SELECT created_at FROM member_feedback LIMIT 0",
    "SELECT id, nickname, preferred_locale FROM member LIMIT 0",
    "SELECT id, party_id, paid_credit, free_credit, total_credit FROM user_credit LIMIT 0",
    "SELECT id, member_id, ended_at, status, character_id, mission_stage FROM video_chatting LIMIT 0",
    "SELECT id, chatting_room_id, video_chatting_id, occurred_at, sender_type, message_type, content FROM chatting_history LIMIT 0",
    "SELECT id, member_id, character_id FROM chatting_room LIMIT 0",
    "SELECT id, member_id, character_id, stage_uid, run_id, axes FROM member_stage_settlement LIMIT 0",
    "SELECT id, party_id, created_at, cancelled_at, provider, order_no, cancelled_amount, granted_paid_credit, granted_bonus_credit, store_environment, store_product_id, result_code, result_msg FROM payment LIMIT 0",
    "SELECT id, party_id, change_amount, paid_amount, free_amount, paid_balance_after, free_balance_after, reason, reference_type, reference_id FROM credit_history LIMIT 0",
    "SELECT id, member_id, rating, comment, platform, locale, granted FROM member_feedback LIMIT 0",
    "SELECT member_id, platform, permission_status, last_reported_at FROM member_notification_permission LIMIT 0",
)


async def check() -> None:
    settings = get_settings()
    if settings.debug or not settings.admin_password or not settings.allowed_host_list:
        raise RuntimeError("Dashboard production security settings are incomplete")
    if not settings.reporting_postgres_user or not settings.reporting_postgres_password:
        raise RuntimeError("Dashboard read-only DB credentials are missing")
    if reporting_engine is None:
        raise RuntimeError("Dashboard reporting engine is unavailable")
    if not (settings.chat_db_host and settings.chat_db_reader_user and settings.chat_db_reader_password):
        raise RuntimeError("Dashboard chat read-only DB credentials are missing")
    if chat_reporting_engine is None:
        raise RuntimeError("Dashboard chat reporting engine is unavailable")
    try:
        async with reporting_engine.connect() as connection:
            read_only = (await connection.execute(text("SHOW default_transaction_read_only"))).scalar_one()
            if read_only != "on":
                raise RuntimeError("Dashboard DB session is not read-only")
            for sql in CHECKS:
                await connection.execute(text(sql))
    finally:
        await reporting_engine.dispose()
    try:
        async with chat_reporting_engine.connect() as connection:
            read_only = (await connection.execute(text("SHOW default_transaction_read_only"))).scalar_one()
            if read_only != "on":
                raise RuntimeError("Dashboard chat DB session is not read-only")
            await connection.execute(text(
                "SELECT id, user_id, character_uid, chapter_uid, locale, status, started_at, "
                "completed_at, opening_dialogue, current_turn_no "
                "FROM runtime.chapter_runs LIMIT 0"
            ))
            await connection.execute(text(
                "SELECT run_id, turn_no, created_at, route, user_message, character_dialogue "
                "FROM runtime.dialogue_turns LIMIT 0"
            ))
    finally:
        await chat_reporting_engine.dispose()
    from app.services.user_journeys import check_connection
    await asyncio.to_thread(check_connection)
    print("dashboard check passed")


if __name__ == "__main__":
    asyncio.run(check())

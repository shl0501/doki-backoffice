from sqlalchemy import inspect

from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chatting_history import ChattingHistory
from app.models.credit.payment import Payment
from app.models.member.member import Member


def test_shared_platform_columns_follow_remote_schema():
    character = inspect(Character).local_table
    assert character.c.chat_enabled.nullable is False
    assert str(character.c.chat_enabled.server_default.arg) == "false"

    history = inspect(ChattingHistory).local_table
    assert history.c.occurred_at.nullable is True
    assert "ix_chatting_history_room_occurred_id" in {
        index.name for index in history.indexes
    }

    payment = inspect(Payment).local_table
    assert payment.c.member_id.nullable is True
    assert next(iter(payment.c.member_id.foreign_keys)).ondelete == "SET NULL"
    assert payment.c.created_at.nullable is False


def test_shared_character_stage_retires_legacy_opening_columns():
    stage_columns = set(inspect(CharacterStage).local_table.c.keys())

    assert {
        "opening_line",
        "opening_audio_url",
        "opening_audio_line",
    }.isdisjoint(stage_columns)


def test_member_payment_deletes_are_delegated_to_the_database():
    payments = inspect(Member).relationships.payments

    assert payments.passive_deletes is True
    assert "delete-orphan" not in payments.cascade

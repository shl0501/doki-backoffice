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


def test_consolidated_stage_models_match_api_service():
    import json
    import subprocess
    import sys
    from pathlib import Path
    from app.db.base import Base
    from sqlalchemy.dialects.postgresql import dialect

    names = ("character", "character_voice", "character_voice_language", "character_stage", "character_clip", "character_media", "character_stage_intro_page", "member_character", "video_chatting")
    def describe(metadata):
        return {name: {
            "columns": [(c.name, c.type.dialect_impl(dialect()).compile(dialect=dialect()), c.nullable) for c in metadata.tables[name].c],
            "indexes": sorted(i.name for i in metadata.tables[name].indexes),
            "unique": sorted(sorted(c.columns.keys()) for c in metadata.tables[name].constraints if c.__class__.__name__ == "UniqueConstraint"),
            "foreign_keys": sorted((tuple(c.column_keys), tuple(e.target_fullname for e in c.elements), c.ondelete) for c in metadata.tables[name].foreign_key_constraints),
        } for name in names}
    import inspect as python_inspect
    source = python_inspect.getsource(describe)
    import textwrap
    program = "import json; import app.models; from app.db.base import Base; from sqlalchemy.dialects.postgresql import dialect\n"
    program += "names=" + repr(names) + "\n" + textwrap.dedent(source) + "\nprint(json.dumps(describe(Base.metadata)))"
    api_root = Path(__file__).resolve().parents[3] / "api-svc"
    expected = json.loads(subprocess.check_output([sys.executable, "-c", program], cwd=api_root))
    assert json.loads(json.dumps(describe(Base.metadata))) == expected

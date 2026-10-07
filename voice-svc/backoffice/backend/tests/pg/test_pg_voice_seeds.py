"""Voice seed loading against a disposable PostgreSQL database."""

from typing import Any

import pytest

from app.commands import seed_voices
from app.db.session import Database
from app.db.voice_ledger_repository import VoiceLedgerRepository
from app.db.voice_seeds import SeedBundle, VoiceSeedConflict, seed_voice_bundles
from tests.pg.safety import PgTestTarget

VOICE_1AI = "61a12029-bc92-4753-97b5-1eb3c71b962c"


def committed_bundles() -> list[SeedBundle]:
    seed_dir = seed_voices.default_seed_dir()
    return seed_voices.load_bundles(seed_dir, seed_voices.select_seed_files(seed_dir, None))


async def counts(owner: Any) -> dict[str, int]:
    tables = (
        "voices",
        "voice_baselines",
        "voice_emotions",
        "voice_emotion_models",
        "voice_publications",
    )
    return {table: await owner.fetchval(f"select count(*)::int from {table}") for table in tables}


async def test_seed_creates_then_verifies_without_rewriting(
    pg_target: PgTestTarget, database: Database, owner: Any
) -> None:
    first = await seed_voices.load_seed(pg_target.url, committed_bundles())
    assert [(row["name"], row["created"], row["emotions"]) for row in first] == [
        ("1-ai", True, 6),
        ("1-en", True, 6),
        ("1-ja", True, 6),
        ("3-ai", True, 6),
        ("4-ai", True, 6),
    ]
    expected = {
        "voices": 5,
        "voice_baselines": 5,
        "voice_emotions": 30,
        "voice_emotion_models": 30,
        "voice_publications": 5,
    }
    assert await counts(owner) == expected

    second = await seed_voice_bundles(database, committed_bundles())
    assert [row["created"] for row in second] == [False] * 5
    assert await counts(owner) == expected

    voice = await VoiceLedgerRepository(database, database).get_voice(VOICE_1AI)
    assert voice is not None
    assert (voice["publication_status"], voice["published_version"]) == ("active", 1)
    assert voice["published"] is not None and len(voice["published"]["emotions"]) == 6
    assert all(model["review_status"] == "approved" for model in voice["emotion_models"])


async def test_a_conflict_in_any_bundle_rolls_back_every_bundle(
    database: Database, owner: Any
) -> None:
    ledger = VoiceLedgerRepository(database, database)
    await ledger.create_voice(
        {"name": "3-ai", "baseline": {"provider_reference_id": "someone-else"}}
    )

    with pytest.raises(VoiceSeedConflict) as raised:
        await seed_voice_bundles(database, committed_bundles())
    assert str(raised.value).startswith("voice seed conflict: 3ai.json:voice.id: DB=")
    assert await owner.fetchval("select count(*)::int from voices") == 1
    assert await ledger.get_voice(VOICE_1AI) is None


async def test_changed_seed_values_are_not_overwritten(database: Database, owner: Any) -> None:
    await seed_voice_bundles(database, committed_bundles())
    changed = committed_bundles()
    changed[0].config["baseline"]["provider_reference_id"] = "changedreference"
    with pytest.raises(VoiceSeedConflict, match="1ai.json:baseline.provider_reference_id"):
        await seed_voice_bundles(database, changed)
    stored = await owner.fetchval(
        "select provider_reference_id from voice_baselines where id=$1",
        __import__("uuid").UUID(committed_bundles()[0].config["baseline"]["id"]),
    )
    assert stored == committed_bundles()[0].config["baseline"]["provider_reference_id"]

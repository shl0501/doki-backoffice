"""Voice seed loading against a disposable PostgreSQL database."""

from typing import Any

import pytest

from app.commands import seed_voices
from app.db.session import Database
from app.db.voice_ledger_repository import VoiceLedgerRepository
from app.db.voice_seeds import SeedBundle, VoiceSeedConflict, seed_voice_bundles
from tests.pg.safety import PgTestTarget

VOICE_1AI = "61a12029-bc92-4753-97b5-1eb3c71b962c"
VOICE_KOF1 = "072c5537-e0de-4ca7-b808-1e8110ef98ed"
# base 하나 Voice(2026-10-21): 생성 잡 없이 baseline 이 곧 neutral 하나.
KO_BASE = sorted([f"ko-F-{i}" for i in range(1, 11)] + [f"ko-M-{i}" for i in range(1, 6)])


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
    assert sorted((row["name"], row["created"], row["emotions"]) for row in first) == sorted(
        [
            ("1-ai", True, 6),
            ("1-en", True, 6),
            ("1-ja", True, 6),
            ("3-ai", True, 6),
            ("4-ai", True, 6),
            *[(name, True, 1) for name in KO_BASE],
        ]
    )
    expected = {
        "voices": 20,
        "voice_baselines": 20,
        "voice_emotions": 45,
        "voice_emotion_models": 45,
        "voice_publications": 20,
    }
    assert await counts(owner) == expected

    second = await seed_voice_bundles(database, committed_bundles())
    assert [row["created"] for row in second] == [False] * 20
    assert await counts(owner) == expected

    # 사람이 알아보는 말은 seed 가 실은 대로 들어가고, 비어 있을 때만 채운다(고친 값은 덮지 않는다).
    korean = await VoiceLedgerRepository(database, database).get_voice(VOICE_KOF1)
    assert korean is not None and korean["display_name"] == "따뜻한 여성"
    assert korean["baselines"][0]["provider_title"] == "ko-F-1"
    await owner.execute(f"update voices set display_name='고친 이름' where id='{VOICE_KOF1}'")
    await seed_voice_bundles(database, committed_bundles())
    assert await owner.fetchval(
        f"select display_name from voices where id='{VOICE_KOF1}'"
    ) == "고친 이름"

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

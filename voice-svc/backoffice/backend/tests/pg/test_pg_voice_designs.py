"""VoiceDesignsRepository against a disposable PostgreSQL database — the SQL guards."""

import uuid
from typing import Any

from app.db.session import Database
from app.db.voice_designs_repository import VoiceDesignsRepository

CANDIDATE = {
    "round": 1,
    "index": 0,
    "object_key": "voice-designs/x/r1-c0.wav",
    "content_type": "audio/wav",
    "bytes": 10,
    "text": "안녕",
    "duration_ms": 900,
}


async def new_design(repo: VoiceDesignsRepository, **extra: Any) -> dict[str, Any]:
    return await repo.create(
        {
            "id": str(uuid.uuid4()),
            "instruction": "밝은 목소리",
            "language": "ko",
            "reference_text": "안녕",
            "seed": 7,
            **extra,
        }
    )


async def voice(owner: Any) -> str:
    voice_id = str(uuid.uuid4())
    await owner.execute(
        "insert into voices (id, name, language) values ($1, $2, 'ko')",
        voice_id,
        f"v-{voice_id[:8]}",
    )
    return voice_id


async def test_create_defaults_and_reads(database: Database, owner: Any) -> None:
    repo = VoiceDesignsRepository(database)
    voice_id = await voice(owner)
    row = await new_design(repo, voice_id=voice_id)
    assert (row["status"], row["rounds"], row["candidates"], row["voice_id"]) == (
        "open",
        0,
        [],
        voice_id,
    )
    assert (await repo.get(row["id"]))["instruction"] == "밝은 목소리"
    assert [r["id"] for r in await repo.list(voice_id=voice_id)] == [row["id"]]
    assert await repo.list(status="cloned") == []


async def test_append_round_is_guarded_by_the_expected_count(
    database: Database, owner: Any
) -> None:
    repo = VoiceDesignsRepository(database)
    row = await new_design(repo)
    first = await repo.append_round(row["id"], expected_rounds=0, candidates=[CANDIDATE])
    assert (first["rounds"], first["candidates"]) == (1, [CANDIDATE])
    assert await repo.append_round(row["id"], expected_rounds=0, candidates=[CANDIDATE]) is None
    second = await repo.append_round(
        row["id"], expected_rounds=1, candidates=[{**CANDIDATE, "round": 2}]
    )
    assert [c["round"] for c in second["candidates"]] == [1, 2]


async def test_clone_records_in_two_phases_once(database: Database, owner: Any) -> None:
    repo = VoiceDesignsRepository(database)
    voice_id = await voice(owner)
    row = await new_design(repo)
    recorded = await repo.record_clone(
        row["id"], selected={"round": 1, "index": 0}, provider_reference_id="fish-1"
    )
    assert (recorded["provider_reference_id"], recorded["selected"]) == (
        "fish-1",
        {"round": 1, "index": 0},
    )
    assert await repo.record_clone(row["id"], selected={}, provider_reference_id="fish-2") is None
    assert await repo.discard(row["id"]) is None  # a Fish model exists
    baseline_id = str(uuid.uuid4())
    done = await repo.complete(row["id"], voice_id=voice_id, baseline_id=baseline_id)
    assert (done["status"], done["voice_id"], done["baseline_id"]) == (
        "cloned",
        voice_id,
        baseline_id,
    )
    assert await repo.complete(row["id"], voice_id=voice_id, baseline_id=baseline_id) is None


async def test_discard_closes_and_voice_delete_detaches(database: Database, owner: Any) -> None:
    repo = VoiceDesignsRepository(database)
    voice_id = await voice(owner)
    row = await new_design(repo, voice_id=voice_id)
    assert (await repo.discard(row["id"]))["status"] == "discarded"
    assert await repo.append_round(row["id"], expected_rounds=0, candidates=[CANDIDATE]) is None
    await owner.execute("delete from voices where id = $1", voice_id)
    assert (await repo.get(row["id"]))["voice_id"] is None

"""RunsRepository against a disposable PostgreSQL database (object store faked)."""

import hashlib
from typing import Any

import pytest

from app.api.errors import ApiError
from app.db.runs_repository import RunsRepository
from app.db.session import Database
from tests.fakes import FakeObjectStore

RUN_ID = "20260809-211209"


def runs(database: Database) -> tuple[RunsRepository, FakeObjectStore]:
    objects = FakeObjectStore()
    return RunsRepository(database, objects), objects  # type: ignore[arg-type]


RUN = {
    "kind": "batch_ab",
    "version": 2,
    "started_at": "2026-08-09T21:12:09.000Z",
    "status": "running",
    "character_id": "1-ai",
    "model": "gpt-5-mini",
    "repetitions": 2,
    "generated_script": True,
    "generator": {"name": "script"},
}


async def seed_run(repo: RunsRepository) -> None:
    lines = [
        {"index": 0, "text": "안녕", "profile_id": "neutral", "cues": ["calm"], "intensity": "low"},
        {"index": 1, "text": "잘 가", "selected_profile_id": "sad"},
    ]
    assert await repo.upsert_run(RUN_ID, {"run": RUN, "lines": lines}) == {
        "run_id": RUN_ID,
        "lines": 2,
    }


async def test_run_upsert_and_reads(database: Database) -> None:
    repo, _ = runs(database)
    await seed_run(repo)
    await repo.upsert_run(
        RUN_ID, {"run": {**RUN, "kind": "realtime", "status": "passed"}, "lines": []}
    )

    run = await repo.get_run(RUN_ID)
    assert run is not None
    assert (run["kind"], run["status"], run["schema_version"]) == ("batch_ab", "passed", 2)
    assert run["started_at"].year == 2026 and run["generator"] == {"name": "script"}
    lines = await repo.get_lines(RUN_ID)
    assert [line["selected_profile_id"] for line in lines] == ["neutral", "sad"]
    assert lines[0]["cues"] == ["calm"]
    assert [row["id"] for row in await repo.list_runs(kind="batch_ab")] == [RUN_ID]
    assert await repo.list_runs(kind="realtime") == []
    assert await repo.get_run("missing") is None


async def test_blind_view_hides_condition_and_failed_calls(database: Database) -> None:
    repo, _ = runs(database)
    await seed_run(repo)
    await repo.upsert_call(
        RUN_ID, 1, "A", 0, {"call": {"status": "passed", "condition": "routed", "profile_id": "p"}}
    )
    await repo.upsert_call(
        RUN_ID, 1, "B", 0, {"call": {"status": "failed", "condition": "baseline"}}
    )
    clips = await repo.get_blind(RUN_ID)
    assert [clip["letter"] for clip in clips] == ["A"]
    assert set(clips[0]) == {
        "run_id",
        "repetition",
        "letter",
        "line_index",
        "object_key",
        "audio_asset_id",
    }
    assert len(await repo.get_calls(RUN_ID)) == 2


async def test_call_audio_needs_the_row_then_records_key_and_hash(database: Database) -> None:
    repo, objects = runs(database)
    await seed_run(repo)
    with pytest.raises(ApiError) as raised:
        await repo.save_call_audio(RUN_ID, 1, "A", 0, b"ID3 ", "audio/mpeg")
    assert raised.value.status == 404 and objects.puts == []

    await repo.upsert_call(
        RUN_ID,
        1,
        "A",
        0,
        {
            "call": {"status": "passed"},
            "evidence": {"started_at": "2026-08-09T21:12:10Z", "total_ms": 12},
        },
    )
    audio = b"ID3 audio"
    result = await repo.save_call_audio(RUN_ID, 1, "A", 0, audio, "audio/mpeg")
    assert result == {"object_key": f"runs/{RUN_ID}/calls/1-A-0.mp3", "bytes": len(audio)}
    # A later JSON write without audio fields keeps them (coalesce).
    await repo.upsert_call(RUN_ID, 1, "A", 0, {"call": {"status": "passed"}})
    (call,) = await repo.get_calls(RUN_ID)
    assert call["object_key"] == result["object_key"]
    assert call["bytes"] == len(audio) and call["content_type"] == "audio/mpeg"
    assert call["sha256"] is None  # sha256 is not coalesced, exactly like the legacy SQL
    await repo.save_call_audio(RUN_ID, 1, "A", 0, audio, "audio/mpeg")
    (call,) = await repo.get_calls(RUN_ID)
    assert call["sha256"] == hashlib.sha256(audio).hexdigest()


async def test_outputs_answer_key_scores_evaluations_and_export(database: Database) -> None:
    repo, _ = runs(database)
    await seed_run(repo)
    await repo.save_output(RUN_ID, "A-01.mp3", b"abc", "audio/mpeg")
    await repo.save_output(RUN_ID, "A-01.mp3", b"abcd", "audio/mpeg")
    with pytest.raises(ApiError):
        await repo.save_output(RUN_ID, "..%2Fescape.mp3", b"x", None)
    assert [(o["name"], o["bytes"]) for o in await repo.get_outputs(RUN_ID)] == [("A-01.mp3", 4)]

    await repo.save_blind_mappings(RUN_ID, [{"repetition": 1, "A": "routed", "B": "baseline"}])
    await repo.save_blind_mappings(RUN_ID, [{"repetition": 1, "A": "baseline", "B": "routed"}])
    assert await repo.get_answer_key(RUN_ID) == [{"repetition": 1, "A": "baseline", "B": "routed"}]

    await repo.save_speaker_scores(RUN_ID, {"A-01-001": 0.72}, "profile-a")
    await repo.save_prosody_segments(
        RUN_ID, [{"id": "A-01-001", "expect": "rise", "verdict": "ok", "delta_st": 1.5}]
    )
    scores = await repo.get_scores(RUN_ID)
    assert scores["speaker"][0]["cosine"] == 0.72 and scores["prosody"][0]["delta_st"] == 1.5

    row = {"repetition": 1, "letter": "A", "criterion": "동일인", "score": 4}
    await repo.save_evaluations(RUN_ID, [row])
    await repo.save_evaluations(RUN_ID, [{**row, "score": 5, "notes": "better"}])
    evaluations = await database.query("select score, notes from run_evaluations")
    assert evaluations == [{"score": 5, "notes": "better"}]

    exported = await repo.export_run(RUN_ID)
    assert exported is not None and exported["run"]["id"] == RUN_ID and len(exported["lines"]) == 2


async def test_studio_session_collection(database: Database, owner: Any) -> None:
    repo, _ = runs(database)
    summary = {
        "status": "ready",
        "started_at": "2026-09-11T01:00:00.000Z",
        "model": "s2-pro",
        "routing": {
            "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
            "classifier_model": "gpt-5-mini",
            "classify_strategy": "single",
            "lines": [{"index": 0, "text": "안녕", "primary_emotion": "neutral"}],
            "line_stats": [
                {
                    "index": 0,
                    "asset_id": "asset-1",
                    "bytes": 1200,
                    "first_audio_ms": 410,
                    "total_ms": 830,
                }
            ],
        },
        "metrics": {"ttfa_ms": 410},
        "timeline": [{"event": "done"}],
    }
    assert await repo.save_studio_session(RUN_ID, summary) == {"run_id": RUN_ID, "saved": True}
    run = await repo.get_run(RUN_ID)
    assert run is not None
    assert (run["kind"], run["status"], run["character_id"]) == (
        "realtime",
        "passed",
        "61a12029-bc92-4753-97b5-1eb3c71b962c",
    )
    assert run["classifier"] == {"model": "gpt-5-mini", "strategy": "single"}
    assert run["metrics"] == {"ttfa_ms": 410} and run["timeline"] == [{"event": "done"}]
    (call,) = await repo.get_calls(RUN_ID)
    assert (call["letter"], call["audio_asset_id"], call["bytes"]) == ("studio", "asset-1", 1200)
    assert await owner.fetchval("select count(*)::int from run_lines") == 1

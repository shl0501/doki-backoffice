"""RunsRepository with a scripted executor and an in-memory object store (no Postgres, no S3)."""

import hashlib
import json

import pytest

from app.api.errors import ApiError
from app.db.runs_repository import RunsRepository
from tests.fakes import FakeExecutor, FakeObjectStore

RUN_ID = "20260809-211209"


def make(db: FakeExecutor | None = None) -> tuple[RunsRepository, FakeExecutor, FakeObjectStore]:
    executor = db or FakeExecutor()
    objects = FakeObjectStore()
    return RunsRepository(executor, objects), executor, objects  # type: ignore[arg-type]


async def test_call_audio_is_404_before_any_upload_when_the_call_row_is_missing() -> None:
    repo, db, objects = make()
    with pytest.raises(ApiError) as raised:
        await repo.save_call_audio(RUN_ID, 1, "A", 0, b"ID3 ", "audio/mpeg")
    assert (raised.value.status, raised.value.message) == (404, "call not found")
    assert objects.puts == []
    assert db.matching(r"^update run_calls") == []


async def test_call_audio_uploads_under_the_call_key_and_records_sha256() -> None:
    repo, db, objects = make(FakeExecutor().on(r"^select 1 from run_calls", [{"?column?": 1}]))
    audio = b"ID3 audio bytes"

    result = await repo.save_call_audio(RUN_ID, 2, "B", 7, audio, "audio/mpeg; charset=binary")

    key = f"runs/{RUN_ID}/calls/2-B-7.mp3"
    assert result == {"object_key": key, "bytes": len(audio)}
    assert objects.puts == [(key, audio, "audio/mpeg; charset=binary")]
    ((_, lookup),) = db.matching(r"^select 1 from run_calls")
    assert lookup == {"run_id": RUN_ID, "repetition": 2, "letter": "B", "line_index": 7}
    ((sql, params),) = db.matching(r"^update run_calls")
    assert "object_key=:object_key, bytes=:bytes, sha256=:sha256, content_type=:content_type" in sql
    assert params["sha256"] == hashlib.sha256(audio).hexdigest()
    assert params["bytes"] == len(audio)
    assert params["content_type"] == "audio/mpeg; charset=binary"


async def test_call_audio_without_known_type_has_no_extension() -> None:
    repo, _db, objects = make(FakeExecutor().on(r"^select 1 from run_calls", [{"x": 1}]))
    result = await repo.save_call_audio(RUN_ID, 1, "studio", 3, b"\x00", None)
    assert result["object_key"] == f"runs/{RUN_ID}/calls/1-studio-3"
    assert objects.puts[0][2] == "application/octet-stream"


@pytest.mark.parametrize("name", ["../A-01.mp3", "a/b.mp3", "a\\b.mp3", "a%2Fb.mp3", "%2E%2E", ""])
async def test_output_names_with_path_characters_are_rejected(name: str) -> None:
    repo, db, objects = make()
    with pytest.raises(ApiError) as raised:
        await repo.save_output(RUN_ID, name, b"x", "audio/mpeg")
    assert raised.value.status == 400
    assert objects.puts == [] and db.calls == []


async def test_save_output_uploads_then_upserts_the_row() -> None:
    repo, db, objects = make()
    result = await repo.save_output(RUN_ID, "A-01.mp3", b"abc", None)
    key = f"runs/{RUN_ID}/outputs/A-01.mp3"
    assert result == {"object_key": key, "bytes": 3}
    assert objects.puts == [(key, b"abc", "application/octet-stream")]
    ((sql, params),) = db.calls
    assert "on conflict (run_id,name) do update" in sql
    assert params == {"run_id": RUN_ID, "name": "A-01.mp3", "object_key": key, "bytes": 3}


async def test_blind_clips_come_only_from_the_runs_blind_view() -> None:
    repo, db, _ = make(FakeExecutor().on(r"runs_blind", [{"run_id": RUN_ID, "letter": "A"}]))
    assert await repo.get_blind(RUN_ID) == [{"run_id": RUN_ID, "letter": "A"}]
    ((sql, _),) = db.calls
    assert "from runs_blind" in sql and "run_calls" not in sql


async def test_answer_key_renames_letters() -> None:
    rows = [{"repetition": 1, "letter_a": "routed", "letter_b": "baseline"}]
    repo, _db, _ = make(FakeExecutor().on(r"run_blind_mappings", rows))
    assert await repo.get_answer_key(RUN_ID) == [{"repetition": 1, "A": "routed", "B": "baseline"}]


async def test_list_runs_filters_kind_only_when_given() -> None:
    repo, db, _ = make()
    await repo.list_runs()
    await repo.list_runs(kind="batch_ab", limit=5)
    (plain_sql, plain_params), (kind_sql, kind_params) = db.calls
    assert "where" not in plain_sql and plain_params == {"limit": 50}
    assert "where kind = :kind" in kind_sql and kind_params == {"limit": 5, "kind": "batch_ab"}
    assert plain_sql.endswith("order by started_at desc limit :limit")


async def test_scores_and_export() -> None:
    db = (
        FakeExecutor()
        .on(r"from run_speaker_scores", [{"clip_id": "A-01-001", "cosine": 0.72}])
        .on(r"^select \* from runs where", [{"id": RUN_ID}])
        .on(r"from run_lines", [{"line_index": 0}])
        .on(r"from run_calls", [{"letter": "A"}])
        .on(r"from run_outputs", [{"name": "A-01.mp3"}])
    )
    repo, _, _ = make(db)
    assert await repo.get_scores(RUN_ID) == {
        "speaker": [{"clip_id": "A-01-001", "cosine": 0.72}],
        "prosody": [],
    }
    assert await repo.export_run(RUN_ID) == {
        "run": {"id": RUN_ID},
        "lines": [{"line_index": 0}],
        "calls": [{"letter": "A"}],
        "outputs": [{"name": "A-01.mp3"}],
    }
    missing, _, _ = make()
    assert await missing.export_run("nope") is None


async def test_upsert_run_applies_the_legacy_defaults() -> None:
    repo, db, _ = make()
    body = {
        "run": {
            "status": "running",
            "model": "gpt",
            "started_at": "2026-08-09T21:12:09.000Z",
            "voice_set": "1-ai",
            "generator": {"name": "g"},
        },
        "lines": [{"index": 0, "text": "hi", "profile_id": "p1", "cues": ["calm"]}],
    }
    assert await repo.upsert_run(RUN_ID, body) == {"run_id": RUN_ID, "lines": 1}
    (run_sql, run), (line_sql, line) = db.calls
    assert "CAST(CAST(:started_at AS text) AS timestamptz)" in run_sql
    assert "on conflict (id) do update set finished_at=excluded.finished_at" in run_sql
    assert run["kind"] == "batch_ab"
    assert run["schema_version"] == 2
    assert run["character_id"] == "1-ai"
    assert run["generated_script"] is False
    assert run["generator"] == '{"name":"g"}'
    assert run["classifier"] is None and run["voice_snapshot"] is None
    assert "on conflict (run_id,line_index) do update" in line_sql
    assert line["selected_profile_id"] == "p1" and line["cues"] == ["calm"]


async def test_upsert_call_keeps_existing_audio_fields_and_falls_back_to_evidence_asset() -> None:
    repo, db, _ = make()
    body = {"call": {"status": "passed"}, "evidence": {"audio_asset_id": "asset-1", "bytes": 10}}
    assert await repo.upsert_call(RUN_ID, 1, "A", 0, body) == {"saved": True}
    ((sql, params),) = db.calls
    assert "object_key=coalesce(excluded.object_key,run_calls.object_key)" in sql
    assert "bytes=coalesce(excluded.bytes,run_calls.bytes)" in sql
    assert params["audio_asset_id"] == "asset-1"
    assert params["condition"] is None and params["error"] is None


async def test_studio_session_is_recorded_as_a_realtime_run() -> None:
    repo, db, _ = make()
    summary = {
        "status": "ready",
        "model": "s2-pro",
        "routing": {
            "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
            "voice_set": "ignored",
            "classifier_model": "gpt-5-mini",
            "classify_strategy": None,
            "lines": [{"index": 0, "text": "안녕"}],
            "line_stats": [{"index": 0, "asset_id": "asset-9", "bytes": 1200, "total_ms": 830}],
        },
        "metrics": {"ttfa_ms": 410},
        "timeline": [{"t": 0}],
    }
    assert await repo.save_studio_session(RUN_ID, summary) == {"run_id": RUN_ID, "saved": True}
    (_, run), (_, line), (_, call), (metrics_sql, metrics) = db.calls
    assert run["kind"] == "realtime" and run["schema_version"] == 1
    assert run["status"] == "passed"
    assert run["character_id"] == "61a12029-bc92-4753-97b5-1eb3c71b962c"
    assert run["finished_at"].endswith("Z") and run["started_at"] == run["finished_at"]
    # JSON.stringify keeps the explicit null strategy and drops the absent usage.
    assert json.loads(run["classifier"]) == {"model": "gpt-5-mini", "strategy": None}
    assert run["voice_matching"] is None
    assert line["text"] == "안녕"
    assert (call["repetition"], call["letter"], call["line_index"]) == (1, "studio", 0)
    assert call["status"] == "passed" and call["audio_asset_id"] == "asset-9"
    assert call["bytes"] == 1200 and call["total_ms"] == 830.0
    assert call["content_type"] == "application/octet-stream"
    assert metrics_sql.startswith("update runs set metrics=:metrics,timeline=:timeline")
    assert metrics["metrics"] == '{"ttfa_ms":410}'


async def test_batch_writes_return_counts() -> None:
    repo, db, _ = make()
    mappings = [{"repetition": 1, "A": "routed", "B": "baseline"}]
    assert await repo.save_blind_mappings(RUN_ID, mappings) == {"saved": 1}
    assert await repo.save_speaker_scores(RUN_ID, {"c1": 0.7, "c2": 0.8}, "profile") == {"saved": 2}
    segments = [{"id": "c1", "verdict": "ok"}]
    assert await repo.save_prosody_segments(RUN_ID, segments) == {"saved": 1}
    await repo.save_evaluations(
        RUN_ID, [{"repetition": 1, "letter": "A", "criterion": "동일인", "score": 4}]
    )
    assert db.calls[0][1] == {
        "run_id": RUN_ID,
        "repetition": 1,
        "letter_a": "routed",
        "letter_b": "baseline",
    }
    assert db.calls[-1][1]["notes"] is None
    assert "scored_at=now()" in db.calls[1][0]

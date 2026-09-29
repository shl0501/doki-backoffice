"""GenerationJobsRepository with a scripted executor (no Postgres, no S3)."""

import json

import pytest

from app.api.errors import ApiError
from app.db.generation_jobs_repository import GenerationJobsRepository
from tests.fakes import FakeExecutor, FakeObjectStore

JOB_ID = "4f0c2b7a-9d31-4a55-8f10-2c6b0a1e77d3"
VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
BASELINE_ID = "bbbbbbbb-2222-4222-8222-222222222222"


def make(
    db: FakeExecutor | None = None,
) -> tuple[GenerationJobsRepository, FakeExecutor, FakeObjectStore]:
    executor = db or FakeExecutor()
    objects = FakeObjectStore()
    return GenerationJobsRepository(executor, objects), executor, objects  # type: ignore[arg-type]


def body(**extra: object) -> dict[str, object]:
    return {
        "config_set": "set-a",
        "voice_id": VOICE_ID,
        "baseline_version_id": BASELINE_ID,
        **extra,
    }


async def test_enqueue_is_409_when_the_same_run_is_already_being_resumed() -> None:
    db = FakeExecutor().on(r"flags->>'resume'", [{"id": "other-job"}])
    repo, db, _ = make(db)
    with pytest.raises(ApiError) as raised:
        await repo.enqueue_job(JOB_ID, body(flags={"resume": "20260819-101010"}))
    assert raised.value.status == 409
    assert raised.value.message == (
        "런 20260819-101010을 재개하는 잡이 이미 대기·실행 중입니다 (other-job)."
    )
    ((sql, params),) = db.calls
    assert "status in ('queued','running')" in sql and "id <> :id" in sql
    assert params == {"resume": "20260819-101010", "id": JOB_ID}


async def test_enqueue_is_idempotent_on_id() -> None:
    db = FakeExecutor().on(r"^insert into generation_jobs", [{"id": JOB_ID}])
    repo, db, _ = make(db)
    flags = {"resume": "r1", "auto_select": True}
    review = {"decisions": {"sad": {"approved": ["a"], "resample": 2}}}
    assert await repo.enqueue_job(JOB_ID, body(flags=flags, review=review)) == {
        "job_id": JOB_ID,
        "enqueued": True,
    }
    ((insert_sql, insert),) = db.matching(r"^insert into generation_jobs")
    assert "on conflict (id) do nothing returning id" in insert_sql
    assert json.loads(insert["flags"]) == flags and json.loads(insert["review"]) == review

    second, _, _ = make()
    assert await second.enqueue_job(JOB_ID, body()) == {"job_id": JOB_ID, "enqueued": False}


async def test_a_resume_closes_the_answered_jobs_of_the_run_in_the_same_transaction() -> None:
    db = FakeExecutor().on(r"^insert into generation_jobs", [{"id": JOB_ID}])
    repo, db, _ = make(db)
    await repo.enqueue_job(JOB_ID, body(flags={"resume": "20260819-101010"}))
    assert db.transactions == 1
    assert db.calls[-2][0].startswith("insert into generation_jobs")
    close_sql, close = db.calls[-1]
    assert "set status = 'done'" in close_sql
    assert "where run_id = :run_id and status = 'awaiting_user' and id <> :id" in close_sql
    assert "finished_at = coalesce(finished_at, now())" in close_sql
    # The run's newest state is picked by updated_at; a closed job must not jump the queue.
    assert "updated_at" not in close_sql
    assert close == {
        "run_id": "20260819-101010",
        "id": JOB_ID,
        "note": f"사람이 답해 재개 잡 {JOB_ID}이 이어받았습니다.",
    }


@pytest.mark.parametrize(
    ("flags", "inserted"),
    [(None, [{"id": JOB_ID}]), ({"auto_select": True}, [{"id": JOB_ID}]), ({"resume": "r1"}, [])],
)
async def test_a_new_run_or_a_repeated_enqueue_closes_nothing(
    flags: object, inserted: list[dict[str, str]]
) -> None:
    db = FakeExecutor().on(r"^insert into generation_jobs", inserted)
    repo, db, _ = make(db)
    await repo.enqueue_job(JOB_ID, body(flags=flags))
    assert db.matching(r"^update generation_jobs") == []


@pytest.mark.parametrize("flags", [None, {"resume": None}, {"resume": ""}, ["resume"]])
async def test_enqueue_without_a_resume_target_skips_the_conflict_check(flags: object) -> None:
    repo, db, _ = make()
    await repo.enqueue_job(JOB_ID, body(flags=flags))
    assert db.matching(r"flags->>'resume'") == []


async def test_list_jobs_strips_log_tail_and_review() -> None:
    db = FakeExecutor().on(r"from generation_runners", [{"id": "runner-1", "config_sets": ["a"]}])
    repo, db, _ = make(db)
    result = await repo.list_jobs(limit=5)
    assert result["runners"] == [{"id": "runner-1", "config_sets": ["a"]}]
    jobs_sql, params = db.calls[0]
    assert "snapshot - 'log_tail'::text as snapshot" in jobs_sql
    assert "review" not in jobs_sql
    assert params == {"limit": 5}


async def test_claim_needs_a_runner_id_before_any_heartbeat() -> None:
    repo, db, _ = make()
    with pytest.raises(ApiError) as raised:
        await repo.claim_job("")
    assert raised.value.status == 400 and db.calls == []


async def test_claim_heartbeats_then_takes_the_oldest_queued_job_with_skip_locked() -> None:
    db = FakeExecutor().on(
        r"^update generation_jobs set status='running'", [{"id": JOB_ID, "status": "running"}]
    )
    repo, db, _ = make(db)
    assert await repo.claim_job("runner-1") == {"id": JOB_ID, "status": "running"}
    (heartbeat_sql, heartbeat), (claim_sql, claim) = db.calls
    assert heartbeat_sql.startswith("insert into generation_runners")
    assert (
        "on conflict (id) do update set last_seen_at = now(), config_sets = excluded.config_sets"
        in heartbeat_sql
    )
    assert heartbeat == {"runner_id": "runner-1", "config_sets": None}
    assert "status='queued' order by created_at limit 1 for update skip locked" in claim_sql
    assert "config_set" not in claim_sql
    assert claim == {"runner_id": "runner-1"}


async def test_claim_honors_the_runner_config_sets() -> None:
    repo, db, _ = make()
    assert await repo.claim_job("runner-1", ["smoke", "full"]) is None
    (_, heartbeat), (claim_sql, claim) = db.calls
    assert heartbeat["config_sets"] == '["smoke","full"]'
    assert "and config_set = any(CAST(:config_sets AS text[]))" in claim_sql
    assert claim == {"runner_id": "runner-1", "config_sets": ["smoke", "full"]}


@pytest.mark.parametrize("config_sets", ["smoke", [1], {"a": 1}])
async def test_claim_rejects_malformed_config_sets(config_sets: object) -> None:
    repo, db, _ = make()
    with pytest.raises(ApiError) as raised:
        await repo.claim_job("runner-1", config_sets)  # type: ignore[arg-type]
    assert raised.value.status == 400 and db.calls == []


async def test_state_save_on_an_unknown_job_is_404() -> None:
    repo, _db, _ = make()
    with pytest.raises(ApiError) as raised:
        await repo.save_job_state("no-such-job", {"status": "running"})
    assert (raised.value.status, raised.value.message) == (404, "generation job not found")


async def test_state_save_coalesces_and_returns_cancel_requested() -> None:
    db = FakeExecutor().on(r"returning cancel_requested", [{"cancel_requested": True}])
    repo, db, _ = make(db)
    snapshot = {
        "state": {"stage": "design-base"},
        "budget_caps": {"tts_calls": 200},
        "log_tail": "…",
    }
    result = await repo.save_job_state(
        JOB_ID, {"status": "awaiting_user", "snapshot": snapshot, "finished": 1}
    )
    assert result == {"cancel_requested": True}
    ((sql, params),) = db.calls
    assert "status = coalesce(CAST(:status AS text), status)" in sql
    assert "snapshot = coalesce(CAST(:snapshot AS jsonb), snapshot), note = :note" in sql
    assert (
        "finished_at = case when CAST(:finished AS boolean) then now() else finished_at end" in sql
    )
    assert params["run_id"] is None and params["note"] is None
    assert params["finished"] is True
    assert json.loads(params["snapshot"]) == snapshot

    await repo.save_job_state(JOB_ID, {})
    assert db.calls[-1][1]["finished"] is False and db.calls[-1][1]["status"] is None


@pytest.mark.parametrize("name", ["../x.wav", "a/b.wav", "a\\b.wav", "a%2Fb.wav", ""])
async def test_asset_names_with_path_characters_are_400_before_lookup(name: str) -> None:
    repo, db, objects = make()
    with pytest.raises(ApiError) as raised:
        await repo.save_job_asset(JOB_ID, name, b"x", "audio/wav")
    assert raised.value.status == 400
    assert raised.value.message == "자산 이름에 경로 문자를 쓸 수 없습니다."
    assert db.calls == [] and objects.puts == []


async def test_asset_for_a_missing_job_is_404_without_upload() -> None:
    repo, _db, objects = make()
    with pytest.raises(ApiError) as raised:
        await repo.save_job_asset(JOB_ID, "cand-0.wav", b"x", "audio/wav")
    assert (raised.value.status, raised.value.message) == (404, "generation job not found")
    assert objects.puts == []


async def test_asset_upload_uses_the_job_prefix_and_writes_no_row() -> None:
    repo, db, objects = make(
        FakeExecutor().on(r"^select id from generation_jobs", [{"id": JOB_ID}])
    )
    result = await repo.save_job_asset(JOB_ID, "design-round-1-cand-0.wav", b"RIFF", None)
    key = f"generation-jobs/{JOB_ID}/design-round-1-cand-0.wav"
    assert result == {"object_key": key, "bytes": 4}
    assert objects.puts == [(key, b"RIFF", "application/octet-stream")]
    assert len(db.calls) == 1


async def test_cancel_reports_the_resulting_status() -> None:
    db = FakeExecutor().on(r"cancel_requested = true", [{"status": "cancelled"}])
    repo, db, _ = make(db)
    assert await repo.cancel_job(JOB_ID) == {"cancelled": True, "status": "cancelled"}
    sql = db.calls[0][0]
    # 러너가 들고 있지 않은 세 상태는 여기서 끝난다 — running 은 목록에 없어야 한다.
    folds = "('queued', 'awaiting_user', 'needs_attention')"
    assert f"status = case when status in {folds} then 'cancelled' else status end" in sql
    assert f"finished_at = case when status in {folds} then coalesce(finished_at, now())" in sql
    assert "'running'" not in sql
    missing, _, _ = make()
    assert await missing.cancel_job("nope") == {"cancelled": False, "status": None}

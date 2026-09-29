"""GenerationJobsRepository against a disposable PostgreSQL database."""

import asyncio
import uuid
from typing import Any

import pytest

from app.api.errors import ApiError
from app.commands.db_apply import apply_schema, schema_files
from app.db.generation_jobs_repository import GenerationJobsRepository
from app.db.session import Database
from tests.fakes import FakeObjectStore
from tests.pg.conftest import _Discard
from tests.pg.safety import PgTestTarget

VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
BASELINE_ID = "bbbbbbbb-2222-4222-8222-222222222222"


def jobs(database: Database) -> tuple[GenerationJobsRepository, FakeObjectStore]:
    objects = FakeObjectStore()
    return GenerationJobsRepository(database, objects), objects  # type: ignore[arg-type]


def job_body(config_set: str = "smoke", **extra: Any) -> dict[str, Any]:
    return {
        "config_set": config_set,
        "voice_id": VOICE_ID,
        "baseline_version_id": BASELINE_ID,
        **extra,
    }


async def enqueue(repo: GenerationJobsRepository, config_set: str = "smoke", **extra: Any) -> str:
    job_id = str(uuid.uuid4())
    assert (await repo.enqueue_job(job_id, job_body(config_set, **extra)))["enqueued"] is True
    return job_id


async def test_schema_apply_is_idempotent(pg_target: PgTestTarget, owner: Any) -> None:
    await apply_schema(pg_target.url, schema_files(), out=_Discard())  # type: ignore[arg-type]
    assert (
        await owner.fetchval(
            "select count(*)::int from information_schema.views where table_name='runs_blind'"
        )
        == 1
    )


async def test_enqueue_is_idempotent_and_get_returns_the_row(database: Database) -> None:
    repo, _ = jobs(database)
    job_id = str(uuid.uuid4())
    assert await repo.enqueue_job(job_id, job_body(flags={"auto_select": True})) == {
        "job_id": job_id,
        "enqueued": True,
    }
    assert await repo.enqueue_job(job_id, job_body("other")) == {
        "job_id": job_id,
        "enqueued": False,
    }
    job = await repo.get_job(job_id)
    assert job is not None
    assert (job["status"], job["config_set"], job["voice_id"]) == ("queued", "smoke", VOICE_ID)
    assert job["flags"] == {"auto_select": True}
    assert await repo.get_job("missing") is None


async def test_duplicate_resume_is_409_until_the_first_job_leaves_the_queue(
    database: Database,
) -> None:
    repo, _ = jobs(database)
    first = await enqueue(repo, flags={"resume": "20260819-101010"})
    with pytest.raises(ApiError) as raised:
        await repo.enqueue_job(str(uuid.uuid4()), job_body(flags={"resume": "20260819-101010"}))
    assert raised.value.status == 409 and first in raised.value.message
    # Re-enqueueing the same id is not a conflict with itself.
    assert (await repo.enqueue_job(first, job_body(flags={"resume": "20260819-101010"})))[
        "enqueued"
    ] is False
    await repo.cancel_job(first)
    await enqueue(repo, flags={"resume": "20260819-101010"})


async def test_a_resume_closes_the_awaiting_jobs_of_that_run_only(database: Database) -> None:
    repo, _ = jobs(database)
    answered = await enqueue(repo)
    other_run = await enqueue(repo)
    folded = await enqueue(repo)
    for job_id, run_id, status in (
        (answered, "run-1", "awaiting_user"),
        (other_run, "run-2", "awaiting_user"),
        (folded, "run-1", "needs_attention"),
    ):
        await repo.save_job_state(
            job_id, {"status": status, "run_id": run_id, "note": "멈춤", "finished": True}
        )
    stamped = (await repo.get_job(answered))["finished_at"]  # type: ignore[index]

    resume = await enqueue(repo, flags={"resume": "run-1", "select_candidate": 0})

    closed = await repo.get_job(answered)
    assert closed is not None
    assert (closed["status"], closed["finished_at"]) == ("done", stamped)
    assert closed["note"] == f"사람이 답해 재개 잡 {resume}이 이어받았습니다."
    assert (await repo.get_job(other_run))["status"] == "awaiting_user"  # type: ignore[index]
    assert (await repo.get_job(folded))["status"] == "needs_attention"  # type: ignore[index]
    assert (await repo.get_job(resume))["status"] == "queued"  # type: ignore[index]


async def test_claim_takes_the_oldest_queued_job_and_records_the_heartbeat(
    database: Database, owner: Any
) -> None:
    repo, _ = jobs(database)
    older = await enqueue(repo)
    newer = await enqueue(repo)
    await owner.execute(
        "update generation_jobs set created_at = now() - interval '1 minute' where id=$1", older
    )

    claimed = await repo.claim_job("runner-1", ["smoke"])
    assert claimed is not None
    assert (claimed["id"], claimed["status"], claimed["runner_id"]) == (
        older,
        "running",
        "runner-1",
    )
    assert claimed["claimed_at"] is not None
    runner = await owner.fetchrow(
        "select last_seen_at, config_sets from generation_runners where id='runner-1'"
    )
    assert runner["last_seen_at"] is not None and runner["config_sets"] == '["smoke"]'

    assert (await repo.claim_job("runner-1"))["id"] == newer  # type: ignore[index]
    assert await repo.claim_job("runner-1") is None
    listed = await repo.list_jobs()
    assert [row["id"] for row in listed["runners"]] == ["runner-1"]
    assert listed["runners"][0]["config_sets"] is None  # the last heartbeat sent no list


async def test_concurrent_claims_never_return_the_same_job(
    database: Database, pg_target: PgTestTarget
) -> None:
    repo, _ = jobs(database)
    queued = {await enqueue(repo) for _ in range(3)}
    other = Database.from_url(pg_target.url, pool_size=4)
    try:
        other_repo, _ = jobs(other)
        results = await asyncio.gather(
            *(
                (repo if index % 2 else other_repo).claim_job(f"runner-{index}")
                for index in range(8)
            )
        )
    finally:
        await other.dispose()
    claimed = [row["id"] for row in results if row is not None]
    assert len(claimed) == len(set(claimed)) == 3
    assert set(claimed) == queued


async def test_claim_honors_config_sets(database: Database, owner: Any) -> None:
    repo, _ = jobs(database)
    smoke = await enqueue(repo, "smoke")
    full = await enqueue(repo, "full")
    await owner.execute(
        "update generation_jobs set created_at = now() - interval '1 minute' where id=$1", smoke
    )

    assert await repo.claim_job("runner-a", ["nothing-here"]) is None
    assert (await repo.claim_job("runner-a", ["full"]))["id"] == full  # type: ignore[index]
    assert await repo.claim_job("runner-a", []) is None
    assert (await repo.claim_job("runner-a"))["id"] == smoke  # type: ignore[index]


async def test_state_save_coalesces_overwrites_note_and_reports_cancel(database: Database) -> None:
    repo, _ = jobs(database)
    job_id = await enqueue(repo)
    snapshot = {
        "state": {"stage": "design-base"},
        "budget_caps": {"tts_calls": 200},
        "log_tail": "tail",
    }
    saved = await repo.save_job_state(
        job_id,
        {"status": "running", "run_id": "20260819-101010", "snapshot": snapshot, "note": "first"},
    )
    assert saved == {"cancel_requested": False}

    await repo.save_job_state(job_id, {"status": None, "note": None})
    job = await repo.get_job(job_id)
    assert job is not None
    assert (job["status"], job["run_id"], job["snapshot"], job["note"]) == (
        "running",
        "20260819-101010",
        snapshot,
        None,
    )
    assert job["finished_at"] is None

    await repo.cancel_job(job_id)
    assert await repo.save_job_state(job_id, {"status": "cancelled", "finished": True}) == {
        "cancel_requested": True
    }
    job = await repo.get_job(job_id)
    assert job is not None and job["status"] == "cancelled" and job["finished_at"] is not None

    with pytest.raises(ApiError) as raised:
        await repo.save_job_state("no-such-job", {"status": "running"})
    assert (raised.value.status, raised.value.message) == (404, "generation job not found")


async def test_list_jobs_strips_log_tail_and_review(database: Database) -> None:
    repo, _ = jobs(database)
    job_id = await enqueue(repo, review={"decisions": {}})
    await repo.save_job_state(job_id, {"snapshot": {"state": {"x": 1}, "log_tail": "noise"}})
    listed = await repo.list_jobs(limit=10)
    (job,) = listed["jobs"]
    assert job["snapshot"] == {"state": {"x": 1}}
    assert "review" not in job
    full = await repo.get_job(job_id)
    assert (
        full is not None
        and full["snapshot"]["log_tail"] == "noise"
        and full["review"] == {"decisions": {}}
    )


async def test_cancel_semantics(database: Database) -> None:
    repo, _ = jobs(database)
    queued = await enqueue(repo)
    running = await enqueue(repo)
    awaiting = await enqueue(repo)
    attention = await enqueue(repo)
    await database.query(
        "update generation_jobs set status='running' where id=:id", {"id": running}
    )
    # 사람 대기 잡은 러너가 finished_at 을 이미 찍고 손을 뗀 상태다.
    await database.query(
        "update generation_jobs set status='awaiting_user', "
        "finished_at='2026-09-26T12:15:58Z' where id=:id",
        {"id": awaiting},
    )
    await database.query(
        "update generation_jobs set status='needs_attention' where id=:id", {"id": attention}
    )

    assert await repo.cancel_job(queued) == {"cancelled": True, "status": "cancelled"}
    assert await repo.cancel_job(running) == {"cancelled": True, "status": "running"}
    assert await repo.cancel_job(awaiting) == {"cancelled": True, "status": "cancelled"}
    assert await repo.cancel_job(attention) == {"cancelled": True, "status": "cancelled"}
    assert await repo.cancel_job("missing") == {"cancelled": False, "status": None}
    queued_row = await repo.get_job(queued)
    running_row = await repo.get_job(running)
    awaiting_row = await repo.get_job(awaiting)
    attention_row = await repo.get_job(attention)
    assert queued_row is not None and queued_row["finished_at"] is not None
    assert (
        running_row is not None
        and running_row["cancel_requested"] is True
        and running_row["finished_at"] is None
    )
    # 러너가 찍은 finished_at 은 그대로(취소 시각으로 덮지 않는다); 없던 잡은 지금 찍는다.
    assert awaiting_row is not None and awaiting_row["finished_at"].isoformat().startswith(
        "2026-09-26T12:15:58"
    )
    assert attention_row is not None and attention_row["finished_at"] is not None
    # 같은 잡을 다시 취소해도 결과는 같다.
    assert await repo.cancel_job(awaiting) == {"cancelled": True, "status": "cancelled"}


async def test_job_assets_need_the_job_and_write_no_row(database: Database, owner: Any) -> None:
    repo, objects = jobs(database)
    with pytest.raises(ApiError) as raised:
        await repo.save_job_asset("missing", "cand-0.wav", b"RIFF", "audio/wav")
    assert raised.value.status == 404 and objects.puts == []
    job_id = await enqueue(repo)
    result = await repo.save_job_asset(job_id, "cand-0.wav", b"RIFF", "audio/wav")
    assert result == {"object_key": f"generation-jobs/{job_id}/cand-0.wav", "bytes": 4}
    assert await owner.fetchval("select count(*)::int from generation_jobs") == 1


async def test_heartbeat_keeps_a_running_runner_alive_and_stale_jobs_close(
    database: Database, owner: Any
) -> None:
    repo, _ = jobs(database)
    alive = await enqueue(repo)
    assert (await repo.claim_job("runner-alive"))["id"] == alive
    dead = await enqueue(repo)
    assert (await repo.claim_job("runner-dead"))["id"] == dead
    await owner.execute(
        "update generation_runners set last_seen_at = now() - interval '1 hour' "
        "where id = 'runner-dead'"
    )
    await repo.heartbeat("runner-alive", ["smoke"])

    assert await repo.fail_stale_jobs(600, "gone") == [dead]
    assert (await repo.get_job(dead))["status"] == "failed"
    assert (await repo.get_job(dead))["note"] == "gone"
    assert (await repo.get_job(alive))["status"] == "running"
    assert await repo.fail_stale_jobs(600, "gone") == []


async def test_latest_run_state_is_the_newest_snapshot_of_the_run(database: Database) -> None:
    repo, _ = jobs(database)
    first = await enqueue(repo)
    await repo.claim_job("r")
    await repo.save_job_state(first, {"run_id": "run-1", "snapshot": {"state": {"stage": "a"}}})
    second = await enqueue(repo, flags={"resume": "run-1"})
    await repo.claim_job("r")
    await repo.save_job_state(second, {"run_id": "run-1", "snapshot": {"state": {"stage": "b"}}})

    assert await repo.latest_run_state("run-1") == {"stage": "b"}
    assert await repo.latest_run_state("run-unknown") is None

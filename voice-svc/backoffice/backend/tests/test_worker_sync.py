"""The run's record outside the worker's disk: S3 mirror, hydrate, prune, beats, stale jobs."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.generation.run_state import WorkRoot
from app.worker.runner import STALE_NOTE
from app.worker.sync import RunFiles, restore_state, strip_screen_fields, work_key
from tests.generation_fakes import pipeline_config, write_resources
from tests.test_worker_runner import (
    RUN_ID,
    FakeChild,
    FakeJobs,
    FakeLedger,
    Harness,
    a_job,
    a_state,
    a_voice,
)


class FakeObjects:
    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.puts: list[str] = []
        self.fail_puts = False

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> dict[str, Any]:
        if self.fail_puts:
            raise OSError("s3 down")
        self.store[key] = data
        self.puts.append(key)
        return {"key": key, "bytes": len(data)}

    async def list_keys(self, prefix: str) -> dict[str, int]:
        return {key: len(data) for key, data in self.store.items() if key.startswith(prefix)}

    async def get_bytes(self, key: str) -> bytes:
        return self.store[key]


def write(root: Path, relative: str, data: bytes = b"x") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def files(tmp_path: Path) -> tuple[RunFiles, FakeObjects, WorkRoot, list[str]]:
    objects, work, warned = FakeObjects(), WorkRoot(tmp_path / "work"), []
    return RunFiles(objects, work, warn=warned.append), objects, work, warned


# -- RunFiles -----------------------------------------------------------------------------------


async def test_push_uploads_run_files_caches_and_logs_but_not_scratch_or_state(
    tmp_path: Path,
) -> None:
    run_files, objects, work, _ = files(tmp_path)
    root = work.root
    write(root, f"runs/{RUN_ID}/emotions/sad/clips/a.mp3")
    write(root, f"runs/{RUN_ID}/design/base-centroid.json", b"{}")
    write(root, f"runs/{RUN_ID}/.work/tmp.wav")
    write(root, "runs/acceptance-standard/anchor/mp3/h.mp3")
    write(root, f"state/{RUN_ID}/state.json", b"{}")
    write(root, f"state/{RUN_ID}/runner.log", b"log")
    write(root, "runs/other-run/x.mp3")

    seen: dict[str, Any] = {}
    assert await run_files.push(RUN_ID, seen) == 0
    assert sorted(objects.puts) == sorted([
        work_key(f"runs/{RUN_ID}/emotions/sad/clips/a.mp3"),
        work_key(f"runs/{RUN_ID}/design/base-centroid.json"),
        work_key("runs/acceptance-standard/anchor/mp3/h.mp3"),
        work_key(f"state/{RUN_ID}/runner.log"),
    ])

    objects.puts.clear()
    assert await run_files.push(RUN_ID, seen) == 0
    assert objects.puts == []  # nothing changed, nothing sent


async def test_a_failed_upload_is_counted_warned_and_retried(tmp_path: Path) -> None:
    run_files, objects, work, warned = files(tmp_path)
    write(work.root, f"runs/{RUN_ID}/a.mp3")
    seen: dict[str, Any] = {}
    objects.fail_puts = True
    assert await run_files.push(RUN_ID, seen) == 1
    assert warned and "a.mp3" in warned[0]
    objects.fail_puts = False
    assert await run_files.push(RUN_ID, seen) == 0
    assert objects.puts == [work_key(f"runs/{RUN_ID}/a.mp3")]


async def test_pull_downloads_only_what_the_disk_lacks(tmp_path: Path) -> None:
    run_files, objects, work, _ = files(tmp_path)
    objects.store[work_key(f"runs/{RUN_ID}/clips/a.mp3")] = b"aaa"
    objects.store[work_key(f"runs/{RUN_ID}/clips/b.mp3")] = b"remote"
    write(work.root, f"runs/{RUN_ID}/clips/b.mp3", b"local")

    stored = await run_files.stored(RUN_ID)
    assert await run_files.pull(stored) == 1
    assert (work.root / f"runs/{RUN_ID}/clips/a.mp3").read_bytes() == b"aaa"
    assert (work.root / f"runs/{RUN_ID}/clips/b.mp3").read_bytes() == b"local"


async def test_seen_from_trusts_s3_only_at_the_same_size(tmp_path: Path) -> None:
    run_files, objects, work, _ = files(tmp_path)
    write(work.root, f"runs/{RUN_ID}/same.mp3", b"123")
    write(work.root, f"runs/{RUN_ID}/grew.mp3", b"123456")
    write(work.root, f"runs/{RUN_ID}/new.mp3", b"1")
    objects.store[work_key(f"runs/{RUN_ID}/same.mp3")] = b"abc"
    objects.store[work_key(f"runs/{RUN_ID}/grew.mp3")] = b"abc"

    seen = run_files.seen_from(RUN_ID, await run_files.stored(RUN_ID))
    await run_files.push(RUN_ID, seen)
    assert sorted(objects.puts) == sorted([
        work_key(f"runs/{RUN_ID}/grew.mp3"), work_key(f"runs/{RUN_ID}/new.mp3"),
    ])


def test_restore_state_writes_the_db_copy_without_screen_grafts(tmp_path: Path) -> None:
    work = WorkRoot(tmp_path / "work")
    state = a_state(design={"candidates": [{"index": 0, "path": "p", "object_key": "k"}]})
    assert restore_state(work, RUN_ID, state) is True
    written = json.loads(work.state_path(RUN_ID).read_text(encoding="utf-8"))
    assert written["design"]["candidates"] == [{"index": 0, "path": "p"}]
    assert restore_state(work, RUN_ID, a_state()) is False  # the disk copy wins
    assert restore_state(work, "other", None) is False
    assert strip_screen_fields({"a": [{"object_key": 1, "b": 2}]}) == {"a": [{"b": 2}]}


# -- the runner with a mirror --------------------------------------------------------------------


@pytest.fixture
def mirrored(tmp_path: Path) -> tuple[Harness, FakeObjects]:
    resources = write_resources(tmp_path / "resources", sets={"test": pipeline_config()})
    house = Harness(
        tmp=tmp_path, resources=resources, work=WorkRoot(tmp_path / "work"),
        jobs=FakeJobs(), ledger=FakeLedger(voice=a_voice()),
    )
    return house, FakeObjects()


def runner_with(house: Harness, objects: FakeObjects, **overrides: Any) -> Any:
    run_files = RunFiles(objects, house.work, warn=lambda _line: None)
    return house.runner(files=run_files, **overrides)


async def test_a_done_run_is_mirrored_then_removed_from_the_disk(mirrored: Any) -> None:
    house, objects = mirrored

    def spawn(_argv: list[str]) -> FakeChild:
        house.write_state(a_state())
        write(house.work.root, f"runs/{RUN_ID}/report.json", b"{}")
        return FakeChild()

    house.jobs.queue.append(a_job())
    house.on_spawn = spawn
    await runner_with(house, objects).tick()

    assert house.jobs.final()["status"] == "done"
    assert work_key(f"runs/{RUN_ID}/report.json") in objects.store
    assert not house.work.run_dir(RUN_ID).exists()
    assert not house.work.state_dir(RUN_ID).exists()


async def test_a_failed_run_stays_on_the_disk(mirrored: Any) -> None:
    house, objects = mirrored
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state(status="failed", note="boom"), exit_code=1)
    await runner_with(house, objects).tick()
    assert house.jobs.final()["status"] == "failed"
    assert house.work.state_path(RUN_ID).is_file()


async def test_a_resume_on_a_fresh_disk_restores_state_and_files_first(mirrored: Any) -> None:
    house, objects = mirrored
    house.jobs.run_states[RUN_ID] = a_state(status="awaiting_user", stage="emotion-loop")
    objects.store[work_key(f"runs/{RUN_ID}/design/base-centroid.json")] = b'{"v":1}'
    seen_at_spawn: dict[str, Any] = {}

    def spawn(_argv: list[str]) -> FakeChild:
        seen_at_spawn["state"] = json.loads(house.work.state_path(RUN_ID).read_text("utf-8"))
        seen_at_spawn["centroid"] = (
            house.work.run_dir(RUN_ID) / "design" / "base-centroid.json"
        ).read_bytes()
        house.write_state(a_state(status="failed", note="stopped"))
        return FakeChild(exit_code=1)

    house.jobs.queue.append(a_job(flags={"resume": RUN_ID}))
    house.on_spawn = spawn
    await runner_with(house, objects).tick()

    assert seen_at_spawn["state"]["status"] == "awaiting_user"
    assert seen_at_spawn["centroid"] == b'{"v":1}'


async def test_the_runner_beats_while_a_job_runs(mirrored: Any) -> None:
    house, objects = mirrored
    child = FakeChild(blocking=True)

    def spawn(_argv: list[str]) -> FakeChild:
        house.write_state(a_state())
        return child

    house.jobs.queue.append(a_job())
    house.on_spawn = spawn
    runner = runner_with(house, objects, heartbeat_seconds=0.0)
    task = asyncio.create_task(runner.tick())
    for _ in range(50):
        if len(house.jobs.beats) >= 2:
            break
        await asyncio.sleep(0.01)
    child.finish()
    await task
    assert len(house.jobs.beats) >= 2


async def test_stale_running_jobs_are_closed_before_claiming(mirrored: Any) -> None:
    house, objects = mirrored
    house.jobs.stale = ["dead-job"]
    runner = runner_with(house, objects)
    assert await runner.close_stale_jobs() == ["dead-job"]
    assert "dead-job" in house.err.getvalue()
    assert STALE_NOTE

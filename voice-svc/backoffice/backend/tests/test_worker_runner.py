"""The generation worker end to end with fakes: no database, no S3, no real child process.

The child is a :class:`FakeChild` whose ``spawn`` callback writes the ``state.json`` a real
pipeline would have written, so claim -> preflight -> running -> snapshot -> finish is exercised
exactly as the worker will run it.
"""

import asyncio
import io
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.generation.run_state import WorkRoot
from app.resources import EMOTION_SCRIPT_SEED_DIR
from app.worker import runner as runner_module
from app.worker.runner import RESUME_NOTE, Runner, runner_id
from tests.generation_fakes import FakeScripts, pipeline_config, write_resources

RUNNER = "test-runner"
JOB_ID = "4f0c2b7a-9d31-4a55-8f10-2c6b0a1e77d3"
VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
BASELINE_ID = "bbbbbbbb-2222-4222-8222-222222222222"
RUN_ID = "20260101-000000"
FISH_KEY = "fake-fish-key-0001"


# -- fakes ------------------------------------------------------------------------------------


class FakeStream:
    def __init__(self, data: bytes = b"") -> None:
        self._chunks = [data] if data else []

    async def read(self, _size: int) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""


class FakeChild:
    """A child that finishes when told to; ``kill`` is the hard stop the runner uses."""

    def __init__(self, *, exit_code: int = 0, stdout: bytes = b"", blocking: bool = False) -> None:
        self.stdout = FakeStream(stdout)
        self.stderr = FakeStream()
        self.exit_code = exit_code
        self.killed = False
        self._done = asyncio.Event()
        if not blocking:
            self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        return self.exit_code

    def kill(self) -> None:
        self.killed = True
        self.exit_code = 1
        self._done.set()

    def finish(self) -> None:
        self._done.set()


@dataclass
class FakeJobs:
    queue: list[dict[str, Any]] = field(default_factory=list)
    listed: list[dict[str, Any]] = field(default_factory=list)
    cancel_from: int | None = None
    save_error: BaseException | None = None
    claims: list[tuple[str, list[str]]] = field(default_factory=list)
    reports: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    assets: dict[str, bytes] = field(default_factory=dict)

    async def claim_job(self, runner: str, config_sets: Any = None) -> dict[str, Any] | None:
        self.claims.append((runner, list(config_sets or [])))
        return self.queue.pop(0) if self.queue else None

    async def save_job_state(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.reports.append((job_id, body))
        if self.save_error is not None:
            raise self.save_error
        cancelled = self.cancel_from is not None and len(self.reports) >= self.cancel_from
        return {"cancel_requested": cancelled}

    async def save_job_asset(
        self, job_id: str, name: str, audio: bytes, content_type: str | None
    ) -> dict[str, Any]:
        key = f"generation-jobs/{job_id}/{name}"
        self.assets[key] = audio
        return {"object_key": key, "bytes": len(audio), "content_type": content_type}

    async def list_jobs(self, *, limit: int = 50) -> dict[str, Any]:
        return {"jobs": self.listed[:limit], "runners": []}

    beats: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    run_states: dict[str, Any] = field(default_factory=dict)

    async def heartbeat(self, runner: str, config_sets: Any = None) -> None:
        self.beats.append(runner)

    async def fail_stale_jobs(self, stale_seconds: float, note: str) -> list[str]:
        closed, self.stale = self.stale, []
        return closed

    async def latest_run_state(self, run_id: str) -> Any:
        return self.run_states.get(run_id)

    def statuses(self) -> list[Any]:
        return [body.get("status") for _, body in self.reports]

    def final(self) -> dict[str, Any]:
        return self.reports[-1][1]


@dataclass
class FakeLedger:
    voice: dict[str, Any] | None = None
    registered: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def get_voice(self, voice_id: Any) -> dict[str, Any] | None:
        return self.voice

    async def register_candidates(
        self, voice_id: Any, body: dict[str, Any]
    ) -> list[dict[str, Any]]:
        self.registered.append((voice_id, body))
        return [{"id": f"model-{index}"} for index, _ in enumerate(body["candidates"])]


def a_voice() -> dict[str, Any]:
    return {
        "id": VOICE_ID,
        "name": "테스트 성우",
        "language": "ko",
        "baselines": [{"id": BASELINE_ID, "provider_reference_id": "base-ref-1"}],
    }


def a_job(**overrides: Any) -> dict[str, Any]:
    return {
        "id": JOB_ID,
        "status": "running",
        "config_set": "test",
        "voice_id": VOICE_ID,
        "baseline_version_id": BASELINE_ID,
        "flags": {},
        "review": None,
        **overrides,
    }


def a_state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "version": 1,
        "run_id": RUN_ID,
        "stage": "done",
        "status": "done",
        "note": None,
        "budget": {"tts_calls": 10, "voice_design_requests": 1, "model_creates": 8},
        "design": {"rounds": 1, "candidates": None, "selected": 0},
        "emotions": {},
    }
    state.update(overrides)
    return state


@dataclass
class Harness:
    tmp: Path
    resources: Path
    work: WorkRoot
    jobs: FakeJobs
    ledger: FakeLedger
    out: io.StringIO = field(default_factory=io.StringIO)
    err: io.StringIO = field(default_factory=io.StringIO)
    argv: list[list[str]] = field(default_factory=list)
    children: list[FakeChild] = field(default_factory=list)
    on_spawn: Callable[[list[str]], FakeChild] | None = None

    def runner(self, **overrides: Any) -> Runner:
        async def spawn(argv: list[str]) -> FakeChild:
            self.argv.append(list(argv))
            child = self.on_spawn(list(argv)) if self.on_spawn else FakeChild()
            self.children.append(child)
            return child

        return Runner(
            jobs=self.jobs,
            ledger=self.ledger,
            work=self.work,
            secrets=[FISH_KEY],
            runner=RUNNER,
            resources_root=self.resources,
            spawn=spawn,
            out=self.out,
            err=self.err,
            watch_seconds=0.01,
            poll_seconds=0.01,
            kill_grace_seconds=0.2,
            make_run_id=lambda: RUN_ID,
            **overrides,
        )

    def write_state(self, state: dict[str, Any]) -> None:
        path = self.work.state_path(state["run_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    def state_writer(self, state: dict[str, Any], **child: Any) -> Callable[[list[str]], FakeChild]:
        def spawn(_argv: list[str]) -> FakeChild:
            self.write_state(state)
            return FakeChild(**child)

        return spawn


@pytest.fixture
def house(tmp_path: Path) -> Harness:
    resources = write_resources(tmp_path / "resources", sets={"test": pipeline_config()})
    return Harness(
        tmp=tmp_path,
        resources=resources,
        work=WorkRoot(tmp_path / "work"),
        jobs=FakeJobs(),
        ledger=FakeLedger(voice=a_voice()),
    )


# -- the happy path ----------------------------------------------------------------------------


async def test_a_claimed_job_runs_the_pipeline_and_registers_the_candidates(
    house: Harness,
) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(
        a_state(
            emotions={
                "neutral": {
                    "reference_id": "clone-1",
                    "final_gate": {"passed": True, "mean": 0.9},
                    "stress": {"passed": True},
                    "acceptance_evidence": {"flags": []},
                },
                "sad": {"reference_id": "clone-2", "final_gate": {"passed": False}},
            }
        ),
        stdout=f"[calibration] 시작\nkey={FISH_KEY}\n".encode(),
    )

    runner = house.runner()
    assert await runner.tick() is True

    assert house.jobs.claims == [(RUNNER, ["test"])]
    assert house.jobs.statuses() == ["running", "done"]
    final = house.jobs.final()
    assert final["finished"] is True
    assert final["run_id"] == RUN_ID
    assert final["snapshot"]["budget_caps"] == pipeline_config()["budget"]
    assert final["snapshot"]["state"]["status"] == "done"
    # Only the gate-passing model becomes a candidate, with the evidence the pipeline gathered.
    voice_id, body = house.ledger.registered[0]
    assert voice_id == VOICE_ID
    assert body["baseline_id"] == BASELINE_ID
    assert body["generation_job_id"] == JOB_ID
    assert body["candidates"] == [
        {
            "emotion": "neutral",
            "candidate_index": 0,
            "provider": "fish",
            "provider_reference_id": "clone-1",
            "title": f"{JOB_ID}-neutral-0",
            "gate": {"passed": True, "mean": 0.9},
            "stress": {"passed": True},
            "acceptance": {"flags": []},
            "provenance": {"run_id": RUN_ID, "final_gate": {"passed": True, "mean": 0.9}},
        }
    ]
    # The log tail rides along with the key masked.
    assert "key=[REDACTED]" in final["snapshot"]["log_tail"]
    assert FISH_KEY not in final["snapshot"]["log_tail"]
    assert (house.work.state_path(RUN_ID).parent / "runner.log").is_file()


async def test_the_child_argv_carries_the_set_the_base_override_and_the_voice_id(
    house: Harness,
) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state())

    await house.runner().tick()

    assert house.argv == [
        [
            sys.executable,
            "-m",
            "app.cli",
            "pipeline",
            "--config=test",
            f"--run-id={RUN_ID}",
            "--base-reference-id=base-ref-1",
            "--voice-actor-name=테스트 성우",
            "--language=ko",
            f"--voice-id={VOICE_ID}",
        ]
    ]


async def test_a_resume_job_passes_only_the_run_id_and_the_decisions_file(
    house: Harness,
) -> None:
    review = {"decisions": {"sad": {"approved": ["sad-s0-a0"], "rejected": []}}}
    house.jobs.queue.append(a_job(flags={"resume": RUN_ID, "select_candidate": 1}, review=review))
    house.on_spawn = house.state_writer(a_state())

    await house.runner().tick()

    decisions_path = house.work.state_path(RUN_ID).parent / "clip-decisions.json"
    assert json.loads(decisions_path.read_text(encoding="utf-8")) == review
    assert house.argv[0][4:] == [
        f"--resume={RUN_ID}",
        "--select-candidate=1",
        f"--clip-decisions={decisions_path}",
        f"--voice-id={VOICE_ID}",
    ]


# -- listening assets ---------------------------------------------------------------------------


async def test_candidate_and_review_audio_are_uploaded_and_grafted_onto_a_snapshot_copy(
    house: Harness,
) -> None:
    candidate = house.work.run_dir(RUN_ID) / "design" / "cand-0.wav"
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_bytes(b"RIFFcandidate")
    clip = house.work.run_dir(RUN_ID) / "emotions" / "sad" / "clips" / "sad-s0-a0.mp3"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"ID3clip")

    state = a_state(
        status="awaiting_user",
        stage="emotion-loop",
        note="클립 검토 대기: sad",
        design={
            "rounds": 2,
            "candidates": [{"index": 0, "path": house.work.rel(candidate)}],
            "selected": None,
        },
        emotions={
            "sad": {
                "passed_clips": [{"id": "sad-s0-a0", "path": house.work.rel(clip)}],
            }
        },
        review={"stage": "clips", "pending": ["sad"]},
    )
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(state)

    await house.runner().tick()

    assert house.jobs.assets == {
        f"generation-jobs/{JOB_ID}/design-round-2-cand-0.wav": b"RIFFcandidate",
        f"generation-jobs/{JOB_ID}/clip-sad-s0-a0.mp3": b"ID3clip",
    }
    final = house.jobs.final()
    assert final["status"] == "awaiting_user"
    assert final["note"] == "클립 검토 대기: sad"
    snapshot = final["snapshot"]["state"]
    assert snapshot["design"]["candidates"][0]["object_key"] == (
        f"generation-jobs/{JOB_ID}/design-round-2-cand-0.wav"
    )
    assert snapshot["emotions"]["sad"]["passed_clips"][0]["object_key"] == (
        f"generation-jobs/{JOB_ID}/clip-sad-s0-a0.mp3"
    )
    # The file on disk is untouched: only the snapshot copy carries object_key.
    on_disk = json.loads(house.work.state_path(RUN_ID).read_text(encoding="utf-8"))
    assert "object_key" not in on_disk["design"]["candidates"][0]
    assert house.ledger.registered == []


async def test_a_failed_upload_is_a_console_line_not_a_failed_job(house: Harness) -> None:
    missing = house.work.run_dir(RUN_ID) / "design" / "gone.wav"
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(
        a_state(design={"rounds": 1, "candidates": [{"index": 0, "path": house.work.rel(missing)}]})
    )

    await house.runner().tick()

    assert house.jobs.statuses() == ["running", "done"]
    assert "청취 자산 업로드 실패 (design-round-1-cand-0.wav)" in house.err.getvalue()


# -- preflight refusals --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        (a_job(config_set="unknown"), "이 러너에 없는 설정 세트입니다: unknown"),
        (a_job(config_set="../etc"), "config_set 형식이 잘못되었습니다"),
        (a_job(voice_id=None), "legacy job은 실행할 수 없습니다"),
        (
            a_job(baseline_version_id="cccccccc-3333-4333-8333-333333333333"),
            "Voice에 속하지 않습니다",
        ),
    ],
    ids=["unknown-set", "bad-set-name", "legacy-job", "foreign-baseline"],
)
async def test_preflight_refusals_fail_the_job_without_spawning(
    house: Harness, job: dict[str, Any], expected: str
) -> None:
    house.jobs.queue.append(job)

    await house.runner().tick()

    assert house.argv == []
    assert house.jobs.statuses() == ["failed"]
    body = house.jobs.final()
    assert body["finished"] is True
    assert expected in body["note"]


@pytest.mark.parametrize(
    ("pools", "expected"),
    [
        ({"emotions": {}, "validation": ["x"]}, "감정 대본이 없습니다 (언어 ko): neutral, sad"),
        (
            {**FakeScripts().pools_by_language["ko"], "validation": []},
            "검증 대본이 없습니다 (언어 ko)",
        ),
    ],
    ids=["no-emotion-lines", "no-validation-lines"],
)
@pytest.mark.parametrize("language", ["ko", "hi"])
async def test_missing_scripts_fail_the_job_before_spawning(
    house: Harness, pools: dict[str, Any], expected: str, language: str
) -> None:
    house.ledger.voice["language"] = language
    house.jobs.queue.append(a_job())
    scripts = FakeScripts(pools_by_language={language: pools})

    await house.runner(scripts=scripts).tick()

    assert house.argv == []
    assert house.jobs.statuses() == ["failed"]
    assert expected.replace("언어 ko", f"언어 {language}") in house.jobs.final()["note"]
    assert scripts.calls == [language]


async def test_hindi_preflight_uses_voice_language_and_its_own_baseline(house: Harness) -> None:
    house.ledger.voice["language"] = "hi"
    seed = json.loads((EMOTION_SCRIPT_SEED_DIR / "hi.json").read_text(encoding="utf-8"))
    scripts = FakeScripts(pools_by_language={"hi": seed})
    prepared = await house.runner(scripts=scripts).preflight(a_job(), ["test"])
    flags = prepared["job"]["flags"]
    assert flags["language"] == "hi"
    assert flags["base_reference_id"] == house.ledger.voice["baselines"][0]["provider_reference_id"]
    assert scripts.calls == ["hi"]


async def test_a_voice_without_a_language_runs_as_korean_and_checks_that_pool(
    house: Harness,
) -> None:
    del house.ledger.voice["language"]
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state())
    scripts = FakeScripts()

    await house.runner(scripts=scripts).tick()

    assert scripts.calls == ["ko"]
    assert "--language=ko" in house.argv[0]


async def test_an_unknown_voice_fails_the_job(house: Harness) -> None:
    house.ledger.voice = None
    house.jobs.queue.append(a_job())

    await house.runner().tick()

    assert house.jobs.statuses() == ["failed"]
    assert "원장에 없습니다" in house.jobs.final()["note"]


# -- cancellation and exits ------------------------------------------------------------------------


async def test_a_job_cancelled_before_the_child_starts_never_spawns(house: Harness) -> None:
    house.jobs.queue.append(a_job())
    house.jobs.cancel_from = 1

    await house.runner().tick()

    assert house.argv == []
    assert house.jobs.statuses() == ["running", "cancelled"]
    assert house.jobs.final()["note"] == "실행 전에 취소되었습니다."


async def test_a_cancel_request_kills_the_child_and_closes_the_job(house: Harness) -> None:
    house.jobs.queue.append(a_job())
    house.jobs.cancel_from = 2  # the first watch report comes back with the cancellation
    house.on_spawn = house.state_writer(
        a_state(status="running", stage="emotion-loop"), blocking=True
    )

    await house.runner().tick()

    assert house.children[0].killed is True
    assert house.jobs.statuses()[-1] == "cancelled"
    assert house.jobs.final()["note"] == "취소 요청으로 중단했습니다 — resume 가능"
    assert "취소 요청 — 자식을 접습니다" in house.out.getvalue()


async def test_a_nonzero_exit_is_failed_with_the_exit_code_in_the_note(house: Harness) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state(status="running"), exit_code=3)

    await house.runner().tick()

    assert house.jobs.statuses() == ["running", "failed"]
    assert house.jobs.final()["note"] == (
        "파이프라인이 종료코드 3로 끝났습니다 — runner.log를 보세요."
    )


async def test_a_clean_exit_with_no_state_file_is_failed(house: Harness) -> None:
    house.jobs.queue.append(a_job())

    await house.runner().tick()

    assert house.jobs.statuses() == ["running", "failed"]
    assert house.jobs.final()["snapshot"]["state"] is None


async def test_needs_attention_comes_straight_from_the_state_file(house: Harness) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(
        a_state(status="needs_attention", stage="emotion-loop", note="접힌 축: sad")
    )

    await house.runner().tick()

    assert house.jobs.statuses() == ["running", "needs_attention"]
    assert house.jobs.final()["note"] == "접힌 축: sad"
    assert house.ledger.registered == []


# -- boot, recovery and shutdown ---------------------------------------------------------------


async def test_leftovers_of_this_runner_are_closed_at_startup(house: Harness) -> None:
    house.jobs.listed = [
        {"id": "job-a", "status": "running", "runner_id": RUNNER, "run_id": "20251231-235959"},
        {"id": "job-b", "status": "running", "runner_id": "other-machine"},
        {"id": "job-c", "status": "done", "runner_id": RUNNER},
    ]

    closed = await house.runner().recover_leftovers()

    assert closed == ["job-a"]
    assert house.jobs.reports == [
        ("job-a", {"status": "failed", "note": RESUME_NOTE, "finished": True})
    ]
    assert "이전 실행의 잔해를 닫았습니다: job-a" in house.err.getvalue()


async def test_shutdown_kills_the_child_and_closes_the_job_with_the_resume_note(
    house: Harness,
) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state(status="running"), blocking=True)
    runner = house.runner()

    task = asyncio.create_task(runner.tick())
    while runner.active is None:
        await asyncio.sleep(0.01)
    await runner.shutdown()
    await task

    assert house.children[0].killed is True
    assert runner.stopping is True
    closing = [body for _, body in house.jobs.reports if body.get("note") == RESUME_NOTE]
    assert closing and closing[0]["status"] == "failed"
    assert "정지 요청 — 자식을 접습니다" in house.out.getvalue()


async def test_an_empty_queue_polls_and_a_report_failure_never_kills_the_loop(
    house: Harness,
) -> None:
    runner = house.runner()

    assert await runner.tick() is False

    house.jobs.queue.append(a_job())
    house.jobs.save_error = RuntimeError("DB가 응답하지 않습니다")
    house.on_spawn = house.state_writer(a_state())

    assert await runner.tick() is True
    assert "상태 보고 실패" in house.err.getvalue()


async def test_serve_stops_after_the_queue_drains(house: Harness) -> None:
    house.jobs.queue.append(a_job())
    house.on_spawn = house.state_writer(a_state())
    runner = house.runner()

    async def stop_soon() -> None:
        while not house.ledger.registered and house.jobs.queue:
            await asyncio.sleep(0.01)
        runner.stopping = True

    await asyncio.gather(runner.serve(), stop_soon())

    assert "러너 test-runner 시작 — 세트 test" in house.out.getvalue()
    assert house.jobs.statuses()[-1] == "done"


# -- identity and startup guard ----------------------------------------------------------------


def test_the_runner_id_prefers_the_env_var_and_falls_back_to_the_hostname() -> None:
    assert runner_id({"VOICE_LAB_RUNNER_ID": "workstation-1"}) == "workstation-1"
    assert runner_id({}) == runner_module.socket.gethostname()


def test_the_worker_command_refuses_to_start_without_a_fish_key(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app import cli

    assert cli.main(["worker"]) == cli.EXIT_FAILED == 1
    assert "FISH_AUDIO_API_KEY가 필요합니다" in capsys.readouterr().err

"""The generation worker: claim a job, spawn the pipeline, watch ``state.json``, report.

Source: voice-lab/runner/serve-runner.mjs. Protocol: docs/generation/runner-protocol.md.
Every decision (job validation, argv, exit -> status, snapshot, asset names) is already ported in
:mod:`app.domain.voice.runner_decisions`; this module is the disk, the child process and the
repository calls.

Intentional changes from the JS:

* The twelve runner-only HTTP routes are gone. Claim, heartbeat, state reports, asset uploads and
  candidate registration go straight to :class:`~app.db.generation_jobs_repository.\
GenerationJobsRepository`, :class:`~app.storage.object_store.ObjectStore` and
  :class:`~app.db.voice_ledger_repository.VoiceLedgerRepository`.
* The child gets ``--voice-id=<uuid>`` instead of the ``VOICE_ID`` environment variable, and the
  informational ``BASELINE_VERSION_ID``/``GENERATION_JOB_ID`` env vars are dropped: nothing read
  them.
* The startup warning about a missing ``API_TOKEN`` is gone (the worker no longer speaks HTTP);
  a missing ``FISH_AUDIO_API_KEY`` still refuses to start, as before.
* Paths inside ``state.json`` are work-root relative, so the uploader resolves them against this
  machine's work root.

The disk is a cache (2026-09-23). The run's record is the DB snapshot (``state``) plus the files
in S3 (:mod:`app.worker.sync`): every report tick pushes new files, a resume first restores
``state.json`` from the newest snapshot and pulls what this disk lacks, and a ``done`` run that is
fully pushed is removed from the disk. So a fresh container or another worker resumes any run.
The runner beats while a job runs, and a ``running`` job whose runner went quiet is closed as
failed (resumable) by the next worker that polls.
"""

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice.emotion_map import EMOTION_IDS
from app.domain.voice.runner_decisions import (
    build_pipeline_args,
    build_snapshot,
    map_result_to_status,
    pending_candidate_uploads,
    pending_clip_review_uploads,
    validate_base_override_flags,
    validate_config_set,
    validate_language_flag,
    with_candidate_assets,
    with_clip_review_assets,
)
from app.domain.voice.runtime_utils import format_run_id, serialize_error
from app.generation.pipeline import DEFAULT_SCRIPT_LANGUAGE, load_config
from app.generation.run_state import WorkRoot
from app.generation.stages.emotion_loop import GATE_CLIP_LIMIT
from app.resources import BACKEND_ROOT, VOICE_RESOURCES, available_config_sets
from app.worker.sync import RunFiles, restore_state

POLL_SECONDS = 5.0
WATCH_SECONDS = 2.0
KEEPALIVE_SECONDS = 10.0
# The screen calls a runner offline after 30 s without a beat.
HEARTBEAT_SECONDS = 10.0
# A running job whose runner has been silent this long is closed as failed (resumable).
STALE_RUNNER_SECONDS = 600.0
LOG_TAIL_LINES = 200
KILL_GRACE_SECONDS = 10.0
STATE_READ_ATTEMPTS = 3
STATE_READ_DELAY = 0.15
LIST_LIMIT = 200

RESUME_NOTE = "runner 재시작으로 중단 — resume 가능"
STALE_NOTE = "worker 가 응답하지 않아 닫았습니다 — resume 가능(다른 worker 도 이어 받는다)"
CANCELLED_BEFORE_START = "실행 전에 취소되었습니다."
CANCELLED_NOTE = "취소 요청으로 중단했습니다 — resume 가능"
LEGACY_JOB = "voice_id와 baseline_version_id가 없는 legacy job은 실행할 수 없습니다."
UNKNOWN_VOICE = "잡의 voice_id가 원장에 없습니다."
UNKNOWN_BASELINE = "선택한 baseline_version_id가 Voice에 속하지 않습니다."
MISSING_SCRIPTS = (
    "감정 대본이 없습니다 (언어 {language}): {missing} — Voice 탭 › 감정 대본에서 줄을 추가하세요."
)
MISSING_VALIDATION = (
    "검증 대본이 없습니다 (언어 {language}) — Voice 탭 › 감정 대본에서 검증 줄을 추가하세요."
)
FEW_VALIDATION = (
    "⚠ 검증 대본이 {count}줄뿐입니다 (언어 {language}) — 최종 게이트는 앞 {gate}줄을 읽습니다."
)
_LINE_BREAK = re.compile(r"\r?\n")
MISSING_FISH_KEY = (
    ".env에 FISH_AUDIO_API_KEY가 필요합니다 — 파이프라인을 실제로 돌리는 것은 이 프로세스입니다."
)

# The child is a separate process so it can be killed and so a crash cannot take the loop down.
# Same interpreter as the worker (no `uv run` layer): kill() reaches the pipeline itself, and a
# container never re-syncs an environment at spawn time.
PIPELINE_COMMAND: tuple[str, ...] = (sys.executable, "-m", "app.cli", "pipeline")


def runner_id(environ: Mapping[str, str] | None = None) -> str:
    """Fixed to the machine (no pid): startup recovery finds leftovers by this name."""

    env = os.environ if environ is None else environ
    return env.get("VOICE_LAB_RUNNER_ID") or socket.gethostname()


class Runner:
    """One job at a time: claim, run, report, repeat."""

    def __init__(
        self,
        *,
        jobs: Any,
        ledger: Any,
        work: WorkRoot,
        scripts: Any = None,
        files: RunFiles | None = None,
        secrets: Sequence[Any] = (),
        runner: str | None = None,
        resources_root: Path = VOICE_RESOURCES,
        pipeline_command: Sequence[str] = PIPELINE_COMMAND,
        cwd: Path = BACKEND_ROOT,
        spawn: Callable[..., Any] | None = None,
        out: TextIO | None = None,
        err: TextIO | None = None,
        poll_seconds: float = POLL_SECONDS,
        watch_seconds: float = WATCH_SECONDS,
        keepalive_seconds: float = KEEPALIVE_SECONDS,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        stale_seconds: float = STALE_RUNNER_SECONDS,
        kill_grace_seconds: float = KILL_GRACE_SECONDS,
        make_run_id: Callable[[], str] = format_run_id,
    ) -> None:
        self.jobs = jobs
        self.ledger = ledger
        self.work = work
        # Emotion script pools (emotion_script_lines). None = no preflight pool check (tests).
        self.scripts = scripts
        # None = no S3 mirror (tests; a bare operator-PC setup still works, disk-only).
        self.files = files
        self.secrets = [secret for secret in secrets if secret]
        self.runner_id = runner or runner_id()
        self.resources_root = resources_root
        self.pipeline_command = list(pipeline_command)
        self.cwd = cwd
        self._spawn = spawn or self._spawn_subprocess
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr
        self.poll_seconds = poll_seconds
        self.watch_seconds = watch_seconds
        self.keepalive_seconds = keepalive_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.stale_seconds = stale_seconds
        self.kill_grace_seconds = kill_grace_seconds
        self.make_run_id = make_run_id
        self.stopping = False
        self.active: dict[str, Any] | None = None

    # -- plumbing ---------------------------------------------------------------------------

    def say(self, message: Any) -> None:
        print(message, file=self.out, flush=True)

    def warn(self, message: Any) -> None:
        print(message, file=self.err, flush=True)

    def message_of(self, error: BaseException) -> str:
        return serialize_error(error, self.secrets)["message"]

    def config_sets(self) -> list[str]:
        """The sets this machine can run = the config files it ships. Re-read every poll."""

        return available_config_sets(root=self.resources_root)

    async def report(self, job_id: str, body: Mapping[str, Any]) -> dict[str, Any] | None:
        """One state report. ``cancel_requested`` in the answer carries a cancellation.

        A failed report is logged and returns ``None`` — the child keeps running.
        """

        try:
            return await self.jobs.save_job_state(job_id, dict(body))
        except Exception as error:  # noqa: BLE001 - a reporting failure must not kill the job
            self.warn(f"상태 보고 실패 ({job_id}): {self.message_of(error)}")
            return None

    async def read_state_file(self, path: Path) -> Any:
        """Read ``state.json``, retrying three times 150 ms apart (the writer renames into it)."""

        for _ in range(STATE_READ_ATTEMPTS):
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                await asyncio.sleep(STATE_READ_DELAY)
        return None

    async def _spawn_subprocess(self, argv: Sequence[str]) -> Any:
        return await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(self.cwd),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    # -- one job ----------------------------------------------------------------------------

    async def preflight(self, job: Mapping[str, Any], config_sets: Sequence[str]) -> dict[str, Any]:
        """Config set, ledger lookups and the injected base override; raises with the job note."""

        validate_config_set(job.get("config_set"), config_sets)
        if not job.get("voice_id") or not job.get("baseline_version_id"):
            raise ValueError(LEGACY_JOB)
        voice = await self.ledger.get_voice(job["voice_id"])
        if voice is None:
            raise ValueError(UNKNOWN_VOICE)
        baseline = next(
            (
                entry
                for entry in voice.get("baselines") or []
                if str(entry["id"]) == str(job["baseline_version_id"])
            ),
            None,
        )
        if baseline is None:
            raise ValueError(UNKNOWN_BASELINE)
        language = voice.get("language") or DEFAULT_SCRIPT_LANGUAGE
        flags = {
            **(job.get("flags") or {}),
            "base_reference_id": baseline["provider_reference_id"],
            "voice_actor_name": voice["name"],
            # The run's script language = the Voice's language (one Voice, one language).
            "language": language,
        }
        validate_base_override_flags(flags)
        validate_language_flag(flags)
        await self._require_script_pools(language)
        effective = {**job, "flags": flags}
        # The caps ride on the snapshot and become the progress scale on screen.
        budget_caps = load_config(job["config_set"], resources_root=self.resources_root)["budget"]
        return {"job": effective, "budget_caps": budget_caps}

    async def _require_script_pools(self, language: str) -> None:
        """Every axis and the validation set must have lines for this language, or the job fails
        here with a note instead of inside the child at the first axis. Resumes are checked too:
        an axis that has not snapshotted its pool yet would otherwise die in Stage 3."""

        if self.scripts is None:
            return
        pools = await self.scripts.pools(language)
        emotions = pools.get("emotions") or {}
        missing = [emotion for emotion in EMOTION_IDS if not emotions.get(emotion)]
        if missing:
            raise ValueError(MISSING_SCRIPTS.format(language=language, missing=", ".join(missing)))
        validation = pools.get("validation") or []
        if not validation:
            raise ValueError(MISSING_VALIDATION.format(language=language))
        if len(validation) < GATE_CLIP_LIMIT:
            self.warn(
                FEW_VALIDATION.format(
                    count=len(validation), language=language, gate=GATE_CLIP_LIMIT
                )
            )

    async def upload_listenables(self, job_id: str, state: Any, uploaded: dict[str, Any]) -> Any:
        """Upload new candidate/review audio and graft ``object_key`` onto a snapshot copy.

        A failed upload is one console line; the job keeps going. The state file is never touched.
        """

        pending = [
            *pending_candidate_uploads(state, uploaded),
            *pending_clip_review_uploads(state, uploaded),
        ]
        for entry in pending:
            try:
                audio = Path(self.work.abs(entry["path"])).read_bytes()
                saved = await self.jobs.save_job_asset(
                    job_id, entry["name"], audio, entry.get("type") or "audio/wav"
                )
                uploaded[entry["name"]] = saved["object_key"]
            except Exception as error:  # noqa: BLE001 - listening audio is not worth a failure
                self.warn(f"청취 자산 업로드 실패 ({entry['name']}): {self.message_of(error)}")
        return with_clip_review_assets(with_candidate_assets(state, uploaded), uploaded)

    def pipeline_argv(
        self, job: Mapping[str, Any], run_id: str, decisions_path: Path | None
    ) -> list[str]:
        args = build_pipeline_args(
            {**job, "run_id": run_id},
            job["config_set"],
            decisions_path=str(decisions_path) if decisions_path else None,
        )
        return [*self.pipeline_command, *args, f"--voice-id={job['voice_id']}"]

    async def run_job(  # noqa: PLR0912, PLR0915 - the JS runJob in one place
        self, job: Mapping[str, Any], config_sets: Sequence[str]
    ) -> None:
        try:
            prepared = await self.preflight(job, config_sets)
        except Exception as error:  # noqa: BLE001 - every refusal becomes the job note
            note = self.message_of(error)
            self.warn(f"잡 {job['id']} 거절: {note}")
            await self.report(job["id"], {"status": "failed", "note": note, "finished": True})
            return
        effective_job, budget_caps = prepared["job"], prepared["budget_caps"]

        flags = job.get("flags") or {}
        run_id = str(flags["resume"]) if flags.get("resume") else self.make_run_id()
        state_file = self.work.state_path(run_id)
        log_file = state_file.parent / "runner.log"

        first = await self.report(job["id"], {"status": "running", "run_id": run_id, "note": None})
        if first and first.get("cancel_requested"):
            await self.report(
                job["id"],
                {
                    "status": "cancelled",
                    "run_id": run_id,
                    "note": CANCELLED_BEFORE_START,
                    "finished": True,
                },
            )
            return

        state_file.parent.mkdir(parents=True, exist_ok=True)
        seen = await self.hydrate(run_id, resume=bool(flags.get("resume")))

        # Clip-review decisions land next to the state file; only the path rides on argv.
        decisions_path = None
        review = job.get("review")
        if flags.get("resume") and (review or {}).get("decisions"):
            decisions_path = state_file.parent / "clip-decisions.json"
            decisions_path.write_text(
                json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        argv = self.pipeline_argv(effective_job, run_id, decisions_path)
        self.say(f"잡 {job['id']} 시작 — run {run_id} ({' '.join(argv)})")

        child = await self._spawn(argv)
        tail: list[str] = []
        readers = [
            asyncio.create_task(self._drain(stream, tail, log_file))
            for stream in (child.stdout, child.stderr)
            if stream is not None
        ]

        cancelled = False

        def cancel() -> None:
            nonlocal cancelled
            if cancelled:
                return
            cancelled = True
            # On win32 kill() is a hard terminate, as it was for Node.
            with contextlib.suppress(ProcessLookupError, OSError):
                child.kill()

        exited = asyncio.ensure_future(child.wait())
        self.active = {
            "job": job,
            "run_id": run_id,
            "child": child,
            "exited": exited,
            "cancel": cancel,
        }

        last_mtime: float = 0.0
        last_report_at = time.monotonic()
        last_beat_at = time.monotonic()
        uploaded: dict[str, Any] = {}

        async def beat() -> None:
            nonlocal last_beat_at
            if time.monotonic() - last_beat_at < self.heartbeat_seconds:
                return
            last_beat_at = time.monotonic()
            try:
                await self.jobs.heartbeat(self.runner_id, config_sets)
            except Exception as error:  # noqa: BLE001 - a missed beat is not a failed job
                self.warn(f"하트비트 실패: {self.message_of(error)}")

        async def pump() -> None:
            nonlocal last_mtime, last_report_at
            try:
                mtime = state_file.stat().st_mtime
            except OSError:
                mtime = 0.0
            keepalive = time.monotonic() - last_report_at >= self.keepalive_seconds
            if mtime == last_mtime and not keepalive:
                return
            last_mtime = mtime
            last_report_at = time.monotonic()
            state = await self.upload_listenables(
                job["id"], await self.read_state_file(state_file), uploaded
            )
            answer = await self.report(
                job["id"],
                {
                    "status": "running",
                    "run_id": run_id,
                    "snapshot": build_snapshot(
                        state=state,
                        budget_caps=budget_caps,
                        log_lines=tail,
                        secrets=self.secrets,
                    ),
                    "note": (state or {}).get("note"),
                },
            )
            if answer and answer.get("cancel_requested"):
                self.say(f"잡 {job['id']} 취소 요청 — 자식을 접습니다.")
                cancel()
            await self.push_files(run_id, seen)

        while not exited.done():
            await asyncio.wait({exited}, timeout=self.watch_seconds)
            if exited.done():
                break
            with contextlib.suppress(Exception):
                await beat()
            with contextlib.suppress(Exception):
                await pump()
        exit_code = await exited
        for reader in readers:
            with contextlib.suppress(Exception):
                await reader
        self.active = None

        # One last upload before the job closes: this snapshot is what stays on screen.
        final_state = await self.upload_listenables(
            job["id"], await self.read_state_file(state_file), uploaded
        )
        unsynced = await self.push_files(run_id, seen)
        snapshot = build_snapshot(
            state=final_state, budget_caps=budget_caps, log_lines=tail, secrets=self.secrets
        )
        if cancelled:
            await self.report(
                job["id"],
                {
                    "status": "cancelled",
                    "run_id": run_id,
                    "snapshot": snapshot,
                    "note": CANCELLED_NOTE,
                    "finished": True,
                },
            )
            self.say(f"잡 {job['id']} 취소됨 (run {run_id}).")
            return

        status = map_result_to_status(final_state, exit_code)
        if status == "done":
            await self.register_candidates(job, run_id, final_state)
        note = (final_state or {}).get("note")
        if note is None and status == "failed":
            note = f"파이프라인이 종료코드 {exit_code}로 끝났습니다 — runner.log를 보세요."
        await self.report(
            job["id"],
            {
                "status": status,
                "run_id": run_id,
                "snapshot": snapshot,
                "finished": True,
                "note": note,
            },
        )
        self.say(f"잡 {job['id']} 종료 — {status} (run {run_id}).")
        if status == "done":
            self.prune(run_id, unsynced)

    # -- the run's record outside this disk ----------------------------------------------------

    async def hydrate(self, run_id: str, *, resume: bool) -> dict[str, tuple[int, float]]:
        """Before the child starts: what S3 holds, and (resume) the state and files this disk lacks.

        Returns the "already pushed" map for :meth:`push_files`. Any failure here is a console
        line — a disk that still has the run resumes as before.
        """

        if self.files is None:
            return {}
        try:
            stored = await self.files.stored(run_id)
            if resume:
                if restore_state(self.work, run_id, await self.jobs.latest_run_state(run_id)):
                    self.say(f"run {run_id}: state.json 을 DB 스냅샷에서 복원했습니다.")
                pulled = await self.files.pull(stored)
                if pulled:
                    self.say(f"run {run_id}: 런 파일 {pulled}개를 S3 에서 내려받았습니다.")
            return self.files.seen_from(run_id, stored)
        except Exception as error:  # noqa: BLE001 - the local disk may still hold the run
            self.warn(f"run {run_id} 복원 실패: {self.message_of(error)}")
            return {}

    async def push_files(self, run_id: str, seen: dict[str, tuple[int, float]]) -> int:
        """Mirror new run files to S3. Returns the failed count (-1 when there is no mirror)."""

        if self.files is None:
            return -1
        try:
            return await self.files.push(run_id, seen)
        except Exception as error:  # noqa: BLE001 - retried on the next tick
            self.warn(f"run {run_id} 파일 동기화 실패: {self.message_of(error)}")
            return 1

    def prune(self, run_id: str, unsynced: int) -> None:
        """A ``done`` run that is fully in S3 leaves this disk; the shared caches stay."""

        if unsynced != 0:
            return
        for directory in (self.work.run_dir(run_id), self.work.state_dir(run_id)):
            shutil.rmtree(directory, ignore_errors=True)

    async def _drain(self, stream: Any, tail: list[str], log_file: Path) -> None:
        """Append every line to ``runner.log`` and keep the last 200 for the snapshot."""

        def push(line: str) -> None:
            tail.append(line)
            if len(tail) > LOG_TAIL_LINES:
                tail.pop(0)

        pending = ""
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            with contextlib.suppress(OSError):
                log_file.parent.mkdir(parents=True, exist_ok=True)
                with log_file.open("a", encoding="utf-8") as handle:
                    handle.write(text)
            lines = _LINE_BREAK.split(pending + text)
            pending = lines.pop()
            for line in lines:
                push(line)
        if pending:
            push(pending)

    async def register_candidates(
        self, job: Mapping[str, Any], run_id: str, final_state: Any
    ) -> None:
        """Gate-passing emotion models become ledger candidates — the only path to a new row.

        The evidence the pipeline gathered (gate, stress, acceptance) rides along; review, draft
        and publish belong to the screen.
        """

        candidates = []
        for emotion, record in ((final_state or {}).get("emotions") or {}).items():
            if not record or not record.get("reference_id"):
                continue
            if not (record.get("final_gate") or {}).get("passed"):
                continue
            index = len(candidates)
            candidates.append(
                {
                    "emotion": emotion,
                    "candidate_index": index,
                    "provider": "fish",
                    "provider_reference_id": record["reference_id"],
                    "title": f"{job['id']}-{emotion}-{index}",
                    "gate": record.get("final_gate"),
                    "stress": record.get("stress"),
                    "acceptance": record.get("acceptance_evidence"),
                    "provenance": {"run_id": run_id, "final_gate": record.get("final_gate")},
                }
            )
        if not candidates:
            return
        registered = await self.ledger.register_candidates(
            job["voice_id"],
            {
                "baseline_id": job["baseline_version_id"],
                "generation_job_id": job["id"],
                "candidates": candidates,
            },
        )
        self.say(f"잡 {job['id']} 후보 {len(registered)}개 등록 → 원장 (검수·발행은 화면에서)")

    # -- boot and loop ----------------------------------------------------------------------

    async def recover_leftovers(self) -> list[str]:
        """Close ``running`` jobs still carrying this runner's name as failed + resume note."""

        listed = await self.jobs.list_jobs(limit=LIST_LIMIT)
        leftovers = [
            job
            for job in listed.get("jobs") or []
            if job.get("status") == "running" and job.get("runner_id") == self.runner_id
        ]
        for job in leftovers:
            await self.report(
                job["id"], {"status": "failed", "note": RESUME_NOTE, "finished": True}
            )
            self.warn(
                f"이전 실행의 잔해를 닫았습니다: {job['id']} (run {job.get('run_id') or '-'})"
            )
        return [job["id"] for job in leftovers]

    async def close_stale_jobs(self) -> list[str]:
        """Jobs left ``running`` by a runner that stopped beating (died, replaced) → failed."""

        closed = await self.jobs.fail_stale_jobs(self.stale_seconds, STALE_NOTE)
        for job_id in closed:
            self.warn(f"응답 없는 worker 의 잡을 닫았습니다: {job_id} (resume 가능)")
        return closed

    async def tick(self) -> bool:
        with contextlib.suppress(Exception):
            await self.close_stale_jobs()
        config_sets = self.config_sets()
        job = await self.jobs.claim_job(self.runner_id, config_sets)
        if not job:
            return False
        await self.run_job(dict(job), config_sets)
        return True

    async def shutdown(self) -> None:
        """Kill the child, wait up to the grace period, close the job and stop the loop."""

        if self.stopping:
            return
        self.stopping = True
        current = self.active
        if current:
            self.say("\n정지 요청 — 자식을 접습니다.")
            with contextlib.suppress(ProcessLookupError, OSError):
                current["child"].kill()
            await asyncio.wait({current["exited"]}, timeout=self.kill_grace_seconds)
            await self.report(
                current["job"]["id"],
                {
                    "status": "failed",
                    "run_id": current["run_id"],
                    "note": RESUME_NOTE,
                    "finished": True,
                },
            )

    async def serve(self) -> None:
        # The first listing doubles as the storage check: unreachable storage never starts polling.
        await self.recover_leftovers()
        self.say(f"러너 {self.runner_id} 시작 — 세트 {', '.join(self.config_sets()) or '없음'}")
        while not self.stopping:
            worked = False
            try:
                worked = await self.tick()
            except Exception as error:  # noqa: BLE001 - one bad poll must not stop the loop
                self.warn(f"폴링 실패: {self.message_of(error)}")
            # A job just handled means look again at once.
            if not self.stopping and not worked:
                await asyncio.sleep(self.poll_seconds)


def install_signal_handlers(runner: Runner) -> None:
    """SIGINT/SIGTERM stop the loop through :meth:`Runner.shutdown`."""

    loop = asyncio.get_running_loop()

    def stop() -> None:
        runner.stopping = True
        asyncio.ensure_future(runner.shutdown())  # noqa: RUF006 - fire and forget on signal

    for name in ("SIGINT", "SIGTERM"):
        received = getattr(signal, name, None)
        if received is None:
            continue
        try:
            loop.add_signal_handler(received, stop)
        except NotImplementedError:  # win32 has no add_signal_handler
            signal.signal(received, lambda *_: stop())

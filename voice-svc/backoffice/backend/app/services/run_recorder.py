"""A/B batch run recording, straight onto the repositories.

Port of ``voice-lab/lib/batch-run-store.mjs``. The JS store spoke HTTP to the backoffice API
(``saveRun`` · ``saveRunCall`` · ``uploadCallAudio`` · ``uploadRunOutput`` ·
``saveBlindMappings``); those runner-only routes are gone, so this recorder executes the same
ordered plan — :func:`app.domain.voice.batch_run.plan_manifest_save` — against
:class:`~app.db.runs_repository.RunsRepository` in this process.

Order is the contract, not a detail: the call row is written **before** its audio, because
``save_call_audio`` refuses (404) to upload audio for a call row that does not exist, which is
how an orphan object is avoided.

**Not ported:** ``writeEvaluationCsv`` and ``writeSummary``. Both were no-ops in the JS, and the
scores they pretended to collect are in fact collected by the Blind screen
(``frontend/src/views/Blind.jsx`` -> ``runCatalog.saveEvaluation`` ->
``POST /api/v1/runs/:id/evaluation`` -> ``RunsRepository.save_evaluations``). Nothing reads an
``evaluation.csv``.
"""

import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from app.domain.voice._js import Clock, utc_now_iso
from app.domain.voice.batch_run import (
    call_key,
    plan_manifest_save,
    seal_blind_step,
    upload_failure_message,
)

AUDIO_CONTENT_TYPE = "audio/mpeg"


class RunRecordingError(RuntimeError):
    """A call row, its audio or an output could not be recorded."""


class RunRecorder:
    """The ``createBatchRunStore`` surface, backed by the runs repository and the object store."""

    engine = "pg"

    def __init__(
        self,
        runs: Any,
        *,
        run_id: str,
        run_dir: str | Path,
        character_id: Any,
        voice_snapshot: Any,
        clock: Clock = utc_now_iso,
        read_file: Callable[[str], bytes] | None = None,
    ) -> None:
        self._runs = runs
        # A seam for the parity replay, whose golden call plans carry placeholder paths.
        self._read_file = read_file or (lambda path: Path(path).read_bytes())
        self.run_id = run_id
        self.run_dir = Path(run_dir)
        self._character_id = character_id
        self._voice_snapshot = voice_snapshot
        self._clock = clock
        self._evidence: dict[str, Any] = {}
        self._uploaded: list[str] = []
        self._lines: list[Any] = []

    # -- inputs -------------------------------------------------------------------------------

    def record_generation(self, generation: Any, lines: Sequence[Any]) -> None:
        """The JS stored the generated script only in the local manifest; the run row keeps the
        generator block, so nothing extra is written here."""

    def record_classification(self, classification: Mapping[str, Any]) -> None:
        self._lines = list(classification["lines"])

    def append_call_evidence(self, item: Mapping[str, Any]) -> None:
        self._evidence[call_key(item)] = item

    def segment_target(self, letter: str, repeat_id: str, line_id: str) -> dict[str, Any]:
        directory = self.run_dir / "segments" / letter / repeat_id
        directory.mkdir(parents=True, exist_ok=True)
        return {
            "path": str(directory / f"line-{line_id}.mp3"),
            "letter": letter,
            "repeatId": repeat_id,
            "lineId": line_id,
        }

    # -- writes -------------------------------------------------------------------------------

    async def save_manifest(self, report: Mapping[str, Any]) -> None:
        steps = plan_manifest_save(
            report,
            run_id=self.run_id,
            character_id=self._character_id,
            lines=self._lines,
            voice_snapshot=self._voice_snapshot,
            evidence=self._evidence,
            uploaded=self._uploaded,
            clock=self._clock,
        )
        for method, *args in steps:
            await self._apply(method, args)

    async def _apply(self, method: str, args: list[Any]) -> None:
        if method == "save_run":
            _run_id, payload = args
            await self._runs.upsert_run(self.run_id, payload)
        elif method == "save_run_call":
            _run_id, call, evidence = args
            await self._runs.upsert_call(
                self.run_id,
                call["repetition"],
                call["letter"],
                call["line_index"],
                {"call": call, "evidence": evidence},
            )
        elif method == "upload_call_audio":
            await self._upload_call_audio(*args[1:])
        else:  # pragma: no cover - plan_manifest_save emits no other step
            raise RunRecordingError(f"알 수 없는 기록 단계입니다: {method}")

    async def _upload_call_audio(
        self, slot: Mapping[str, Any], output: Any, content_type: str
    ) -> None:
        key = call_key({**slot, "line_index": slot["lineIndex"]})
        try:
            audio = self._read_file(str(output))
            await self._runs.save_call_audio(
                self.run_id,
                slot["repetition"],
                slot["letter"],
                slot["lineIndex"],
                audio,
                content_type,
            )
        except Exception as error:
            raise RunRecordingError(
                upload_failure_message(self.run_id, key, str(error))
            ) from error
        self._uploaded.append(key)

    async def save_combined(self, letter: str, repeat_id: str, local_path: str | Path) -> dict:
        """One A/B concatenation as a run output; the object key goes into the manifest."""

        name = f"{letter}-{repeat_id}.mp3"
        saved = await self._runs.save_output(
            self.run_id, name, self._read_file(str(local_path)), AUDIO_CONTENT_TYPE
        )
        return {"output": saved["object_key"]}

    async def seal_blind(self, mappings: Sequence[Mapping[str, Any]]) -> None:
        """The per-repetition answer key, stored verbatim and once, before anyone scores."""

        _method, _run_id, rows = seal_blind_step(self.run_id, mappings)
        await self._runs.save_blind_mappings(self.run_id, rows)

    def cleanup_local(self) -> None:
        shutil.rmtree(self.run_dir, ignore_errors=True)

"""A/B batch run recording rules: manifest payload, call/evidence order, uploads, blind seal.

Source: voice-lab/lib/batch-run-store.mjs (the pure decisions). The store itself (HTTP client,
local file reads) is replaced by ``run_recorder`` in Task 6, which executes this plan. The JS
``writeEvaluationCsv``/``writeSummary`` were no-ops and are intentionally not ported.
"""

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from ._js import Clock, js_str, prop, truthy, utc_now_iso

FINISHED_STATUSES = ("passed", "failed", "classified_only")


def call_key(row: Mapping[str, Any]) -> str:
    """``repetition/letter/line_index`` — joins a manifest call with its evidence."""

    parts = (prop(row, 'repetition'), prop(row, 'letter'), prop(row, 'line_index'))
    return "/".join(js_str(part) for part in parts)


def batch_run_payload(
    report: Mapping[str, Any],
    *,
    character_id: Any,
    lines: Sequence[Any],
    voice_snapshot: Any,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    finished = report.get("status") in FINISHED_STATUSES
    return {
        "run": {
            **report,
            "kind": "batch_ab",
            "character_id": character_id,
            "finished_at": clock() if finished else None,
        },
        "lines": lines,
        "voice_snapshot": voice_snapshot,
    }


def needs_audio_upload(call: Mapping[str, Any], uploaded: Collection[str]) -> bool:
    """Only passed calls whose audio is still local (no asset id) and not uploaded yet."""

    return (
        prop(call, "status") == "passed"
        and not truthy(prop(call, "audio_asset_id"))
        and truthy(prop(call, "output"))
        and call_key(call) not in uploaded
    )


def plan_manifest_save(
    report: Mapping[str, Any],
    *,
    run_id: str,
    character_id: Any,
    lines: Sequence[Any],
    voice_snapshot: Any,
    evidence: Mapping[str, Any],
    uploaded: Collection[str],
    clock: Clock = utc_now_iso,
) -> list[tuple[Any, ...]]:
    """Ordered writes for one manifest save: run, then every call (with its evidence or ``{}``),
    then audio uploads — rows must exist before their audio (the API 404s otherwise)."""

    payload = batch_run_payload(
        report, character_id=character_id, lines=lines, voice_snapshot=voice_snapshot, clock=clock
    )
    steps: list[tuple[Any, ...]] = [("save_run", run_id, payload)]
    for call in report["results"]:
        steps.append(("save_run_call", run_id, call, evidence.get(call_key(call), {})))
    pending: list[str] = []
    for call in report["results"]:
        key = call_key(call)
        if needs_audio_upload(call, [*uploaded, *pending]):
            pending.append(key)
            slot = {
                "repetition": call["repetition"],
                "letter": call["letter"],
                "lineIndex": call["line_index"],
            }
            steps.append(("upload_call_audio", run_id, slot, call["output"], "audio/mpeg"))
    return steps


def upload_failure_message(run_id: str, key: str, error_message: str) -> str:
    return f"call 오디오를 백오피스 API에 올리지 못했습니다 (run {run_id}, {key}): {error_message}"


def seal_blind_step(run_id: str, mappings: Sequence[Mapping[str, Any]]) -> tuple[str, str, list]:
    """The blind answer key is stored verbatim, once, before anyone scores."""

    return ("save_blind_mappings", run_id, list(mappings))

"""Worker decisions: job validation, job -> pipeline argv, exit -> status, snapshot assembly and
listening-asset bookkeeping. Pure: disk, network and child processes live in app.worker.

Source: voice-lab/runner/runner-lib.mjs. Protocol: runner-protocol.md.

Intentional change (Task 4a #2): :func:`build_pipeline_args` raises when a new run has no run
id, instead of emitting ``--run-id=undefined``.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.domain.voice.languages import LANGUAGE_TAG

from ._js import (
    UNDEFINED,
    coalesce,
    is_nullish,
    is_number,
    js_str,
    js_trim,
    json_stringify,
    prop,
    truthy,
    u16_len,
)
from .errors import VoiceDomainError
from .reference_id import is_reference_id
from .runtime_utils import redact_secrets

CONFIG_SET_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
FINAL_STATUSES = ("done", "awaiting_user", "needs_attention")


def validate_config_set(name: Any, available_sets: Sequence[str] = ()) -> str:
    """Name format (it becomes ``pipeline-config.<set>.json``) and presence on this worker."""

    if not isinstance(name, str) or not CONFIG_SET_PATTERN.fullmatch(name):
        raise VoiceDomainError(
            f"config_set 형식이 잘못되었습니다: {json_stringify(name)} (영숫자·하이픈·밑줄만)"
        )
    if name not in available_sets:
        have = ", ".join(available_sets) or "없음"
        raise VoiceDomainError(f"이 러너에 없는 설정 세트입니다: {name} (가진 것: {have})")
    return name


def validate_base_override_flags(flags: Any = None) -> dict[str, Any]:
    """``base_reference_id``: a reference id; ``voice_actor_name``: 1-100 chars, no ``=``."""

    reference_id = prop(flags, "base_reference_id")
    if not is_nullish(reference_id) and not is_reference_id(reference_id):
        raise VoiceDomainError(
            f"base_reference_id 형식이 잘못되었습니다: {json_stringify(reference_id)} "
            "(영숫자·하이픈·밑줄 1~128자)"
        )
    actor = prop(flags, "voice_actor_name")
    if not is_nullish(actor) and (
        not isinstance(actor, str) or not js_trim(actor) or "=" in actor or u16_len(actor) > 100
    ):
        raise VoiceDomainError(f"voice_actor_name 형식이 잘못되었습니다: {json_stringify(actor)}")
    return {"referenceId": coalesce(reference_id, None), "actorName": coalesce(actor, None)}


def validate_language_flag(flags: Any = None) -> str | None:
    """``language``: a language tag like ``voices.language`` (ko·en·ja), or absent."""

    value = prop(flags, "language")
    if is_nullish(value):
        return None
    if not isinstance(value, str) or LANGUAGE_TAG.fullmatch(value) is None:
        raise VoiceDomainError(
            f"language 형식이 잘못되었습니다: {json_stringify(value)} (ko·en·ja 같은 언어 태그)"
        )
    return value


def build_pipeline_args(job: Any, config_path: str, *, decisions_path: Any = None) -> list[str]:
    """New run: ``--config=<path> --run-id=<run_id>``; resume: ``--resume=<run id>``.

    Base overrides only apply to new runs; candidate selection, axis rebuild and clip decisions
    ride on both. Inconsistent combinations are rejected by the pipeline itself.
    """

    flags = coalesce(prop(job, "flags"), {})
    resume = prop(flags, "resume")
    if truthy(resume):
        args = [f"--resume={js_str(resume)}"]
    else:
        run_id = prop(job, "run_id")
        if is_nullish(run_id) or run_id == "":
            raise VoiceDomainError(
                "새 런을 시작할 run_id가 잡에 없습니다 — "
                "--run-id 없이 파이프라인을 띄우지 않습니다."
            )
        args = [f"--config={config_path}", f"--run-id={js_str(run_id)}"]
        if truthy(prop(flags, "base_reference_id")):
            args.append(f"--base-reference-id={js_str(flags['base_reference_id'])}")
        if truthy(prop(flags, "voice_actor_name")):
            args.append(f"--voice-actor-name={js_str(flags['voice_actor_name'])}")
        # The script language rides on new runs only; a resumed run keeps the one in its state.
        if truthy(prop(flags, "language")):
            args.append(f"--language={js_str(flags['language'])}")
    select = prop(flags, "select_candidate")
    if not is_nullish(select):
        args.append(f"--select-candidate={js_str(select)}")
    if truthy(prop(flags, "auto_select")):
        args.append("--auto-select")
    if truthy(prop(flags, "rebuild_axis")):
        args.append(f"--rebuild-axis={js_str(flags['rebuild_axis'])}")
        if truthy(prop(flags, "rebuild_mode")):
            args.append(f"--rebuild-mode={js_str(flags['rebuild_mode'])}")
    if truthy(decisions_path):
        args.append(f"--clip-decisions={js_str(decisions_path)}")
    return args


def map_result_to_status(state: Any, exit_code: Any) -> str:
    """Non-zero exit -> failed; exit 0 keeps done/awaiting_user/needs_attention, else failed."""

    if not (is_number(exit_code) and exit_code == 0):
        return "failed"
    status = prop(state, "status")
    return status if status in FINAL_STATUSES else "failed"


def build_snapshot(
    *,
    state: Any = None,
    budget_caps: Any = None,
    log_lines: Iterable[Any] = (),
    secrets: Iterable[Any] = (),
) -> dict[str, Any]:
    """``{state, budget_caps, log_tail}``: state verbatim, log joined with secrets redacted."""

    text = "\n".join("" if is_nullish(line) else js_str(line) for line in log_lines)
    return {
        "state": state,
        "budget_caps": budget_caps,
        "log_tail": redact_secrets(text, [s for s in secrets if truthy(s)]),
    }


def candidate_asset_name(state: Any, candidate: Mapping[str, Any]) -> str:
    rounds = coalesce(prop(prop(state, "design"), "rounds"), 1)
    return f"design-round-{js_str(rounds)}-cand-{js_str(prop(candidate, 'index'))}.wav"


def pending_candidate_uploads(
    state: Any, uploaded: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    candidates = prop(prop(state, "design"), "candidates")
    if not isinstance(candidates, list):
        return []
    done = uploaded or {}
    entries = [
        {"name": candidate_asset_name(state, candidate), "path": candidate["path"]}
        for candidate in candidates
        if truthy(prop(candidate, "path")) and prop(candidate, "index") is not UNDEFINED
    ]
    return [entry for entry in entries if not truthy(done.get(entry["name"]))]


def clip_review_asset_name(clip: Mapping[str, Any]) -> str:
    return f"clip-{js_str(prop(clip, 'id'))}.mp3"


def pending_clip_review_uploads(
    state: Any, uploaded: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    review = prop(state, "review")
    if prop(review, "stage") != "clips":
        return []
    done = uploaded or {}
    pending = []
    for axis in coalesce(prop(review, "pending"), []):
        for clip in coalesce(prop(prop(prop(state, "emotions"), axis), "passed_clips"), []):
            if not truthy(prop(clip, "path")) or not truthy(prop(clip, "id")):
                continue
            name = clip_review_asset_name(clip)
            if not truthy(done.get(name)):
                pending.append({"name": name, "path": clip["path"], "type": "audio/mpeg"})
    return pending


def with_clip_review_assets(state: Any, uploaded: Mapping[str, Any] | None = None) -> Any:
    """Snapshot copy with ``object_key`` on uploaded clips of pending axes; same object if none."""

    done = uploaded or {}
    review = prop(state, "review")
    if prop(review, "stage") != "clips" or not done:
        return state
    pending_axes = set(coalesce(prop(review, "pending"), []))
    changed = False
    emotions = {}
    for axis, record in coalesce(prop(state, "emotions"), {}).items():
        clips = prop(record, "passed_clips")
        if axis not in pending_axes or not isinstance(clips, list):
            emotions[axis] = record
            continue
        updated = []
        for clip in clips:
            key = done.get(clip_review_asset_name(clip)) if truthy(prop(clip, "id")) else None
            if not truthy(key):
                updated.append(clip)
                continue
            changed = True
            updated.append({**clip, "object_key": key})
        emotions[axis] = {**record, "passed_clips": updated}
    return {**state, "emotions": emotions} if changed else state


def with_candidate_assets(state: Any, uploaded: Mapping[str, Any] | None = None) -> Any:
    """Snapshot copy with ``object_key`` on uploaded voice-design candidates."""

    done = uploaded or {}
    candidates = prop(prop(state, "design"), "candidates")
    if not isinstance(candidates, list) or not done:
        return state
    updated = []
    for candidate in candidates:
        key = done.get(candidate_asset_name(state, candidate))
        updated.append({**candidate, "object_key": key} if truthy(key) else candidate)
    return {**state, "design": {**state["design"], "candidates": updated}}

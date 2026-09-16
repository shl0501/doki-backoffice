"""Materialize a recorded run back into the layout the scoring commands read.

Port of ``voice-lab/lib/run-restore.mjs``. The JS asked the backoffice API for
``GET /runs/:id/export`` and downloaded each object over HTTP; that route is gone, so the
restore reads the repositories directly (``get_run`` · ``get_lines`` · ``get_calls`` ·
``get_outputs``) and pulls audio out of the object store with ``ObjectStore.get_bytes``.

Runs recorded in the product-API era carry ``audio_asset_id`` instead of ``object_key``; those
clips still come from the product API (``GET /tts/assets/:id/content``) through the 8787 client,
exactly as the JS did. Without a client configured such a call is reported, not guessed at.

An already-restored directory (one holding ``manifest.json``) is reused as a cache, as before.
"""

import json
import re
from pathlib import Path
from typing import Any

from app.domain.voice._js import coalesce, prop

RUN_ID_PATTERN = re.compile(r"[\w-]+")
MANIFEST = "manifest.json"
RESTORED_FROM = "run-catalog-repository"
NO_PRODUCT_CLIENT = (
    "이 런의 오디오는 제품 API 자산(audio_asset_id)입니다 — 제품 API 클라이언트가 필요합니다."
)


def segment_path(run_dir: Path, call: Any) -> Path:
    repeat_id = f"{int(prop(call, 'repetition')):02d}"
    line_id = f"{int(prop(call, 'line_index')) + 1:03d}"
    return run_dir / "segments" / str(prop(call, "letter")) / repeat_id / f"line-{line_id}.mp3"


def manifest_line(line: Any) -> dict[str, Any]:
    return {
        "index": prop(line, "line_index"),
        "text": prop(line, "text"),
        "annotated_text": prop(line, "annotated_text"),
        "selected_profile_id": prop(line, "selected_profile_id"),
        "primary_emotion": prop(line, "primary_emotion"),
        "intensity": prop(line, "intensity"),
        "cues": prop(line, "cues"),
        "reason": prop(line, "reason"),
    }


def build_manifest(run: Any, lines: Any, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The v2 manifest the scoring tools read."""

    return {
        "version": coalesce(prop(run, "schema_version"), 2),
        "restored_from": RESTORED_FROM,
        "started_at": prop(run, "started_at"),
        "status": prop(run, "status"),
        "profile_file": prop(run, "profile_file"),
        "voice_snapshot": coalesce(prop(run, "voice_snapshot"), None),
        "model": prop(run, "model"),
        "temperature": prop(run, "temperature"),
        "top_p": prop(run, "top_p"),
        "repetitions": prop(run, "repetitions"),
        "baseline_profile_id": prop(run, "baseline_profile_id"),
        "planned_fish_calls": prop(run, "planned_fish_calls"),
        "lines": [manifest_line(line) for line in lines],
        "results": results,
    }


class RunNotFound(LookupError):
    """No such run in the catalog."""


async def materialize_run_dir(
    run_id: str,
    *,
    runs: Any,
    objects: Any,
    work_root: Path,
    voice_svc: Any = None,
) -> dict[str, Any]:
    """Return ``{run_dir, engine}``; ``engine == "pg"`` means the scores belong in the database."""

    if not RUN_ID_PATTERN.fullmatch(str(run_id)):
        raise ValueError(f"런 ID 형식이 아닙니다: {run_id}")
    run_dir = work_root / "results" / str(run_id)
    if (run_dir / MANIFEST).is_file():
        return {"run_dir": run_dir, "engine": "pg"}

    run = await runs.get_run(run_id)
    if not run:
        raise RunNotFound(f"카탈로그에 없는 런입니다: {run_id}")
    lines = await runs.get_lines(run_id)
    calls = await runs.get_calls(run_id)

    results: list[dict[str, Any]] = []
    for call in calls:
        entry: dict[str, Any] = {
            "repetition": prop(call, "repetition"),
            "letter": prop(call, "letter"),
            "condition": prop(call, "condition"),
            "line_index": prop(call, "line_index"),
            "profile_id": prop(call, "profile_id"),
            "status": prop(call, "status"),
        }
        asset_id = prop(call, "audio_asset_id")
        object_key = prop(call, "object_key")
        if prop(call, "status") == "passed" and (asset_id or object_key):
            local = segment_path(run_dir, call)
            local.parent.mkdir(parents=True, exist_ok=True)
            if asset_id:
                if voice_svc is None:
                    raise RuntimeError(NO_PRODUCT_CLIENT)
                audio = await voice_svc.audio_asset(asset_id)
            else:
                audio = await objects.get_bytes(object_key)
            local.write_bytes(audio)
            entry["output"] = str(local)
        results.append(entry)

    manifest = build_manifest(run, lines, results)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return {"run_dir": run_dir, "engine": "pg"}

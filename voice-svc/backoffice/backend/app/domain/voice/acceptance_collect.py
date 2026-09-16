"""Acceptance evidence collection plan and registry note (the pure part of acceptance-collect).

Source: voice-lab/lib/acceptance-collect.mjs. Generation, measurement and caching I/O stay with
the evaluation command (Task 6); ``root`` replaces the old ``PIPELINE_ROOT`` constant.
"""

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from ._js import Clock, js_str, json_stringify, node_join, prop, strict_equal, utc_now_iso
from .registry import set_name_for


def anchor_cache_id(
    config: Mapping[str, Any], anchor_reference_id: Any, cues: Any, text: Any
) -> str:
    """Neutral-voice take cache key: same voice, cues, text and TTS settings -> same file."""

    key = json_stringify(
        {
            "reference_id": anchor_reference_id,
            "cues": cues,
            "model": config["fish"]["model"],
            "defaults": config["fish"]["tts_defaults"],
            "text": text,
        }
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def acceptance_plan(
    config: Mapping[str, Any],
    *,
    emotion: Mapping[str, Any],
    model: Mapping[str, Any],
    anchor: Mapping[str, Any],
    lines: Sequence[Any],
    emotional_lines: Sequence[Any] = (),
    root: str,
) -> dict[str, Any]:
    """Work folders, per-clip mp3 paths and cache ids (shared by dry-run and real runs)."""

    work_root = node_join(root, "runs", f"acceptance-{set_name_for(config)}")
    anchor_dir = node_join(work_root, "anchor")
    cues = emotion["cue_ladder"][0]
    directory = node_join(work_root, f"{js_str(emotion['id'])}-v{js_str(prop(model, 'version'))}")
    reference_id = prop(anchor, "reference_id")

    def target(prefix: str, texts: Sequence[Any]) -> list[dict[str, Any]]:
        return [
            {
                "index": index,
                "text": text,
                "id": f"{prefix}{index:02d}",
                "mp3": node_join(directory, "mp3", f"{prefix}{index:02d}.mp3"),
            }
            for index, text in enumerate(texts)
        ]

    def anchored(texts: Sequence[Any]) -> list[dict[str, Any]]:
        clips = []
        for index, text in enumerate(texts):
            clip_id = anchor_cache_id(config, reference_id, cues, text)
            clips.append(
                {
                    "index": index,
                    "text": text,
                    "id": clip_id,
                    "mp3": node_join(anchor_dir, "mp3", f"{clip_id}.mp3"),
                }
            )
        return clips

    return {
        "workRoot": work_root,
        "anchorDir": anchor_dir,
        "dir": directory,
        "cues": cues,
        "targetClips": target("l", lines),
        "anchorClips": anchored(lines),
        "emotionalTargetClips": target("e", emotional_lines),
        "emotionalAnchorClips": anchored(emotional_lines),
    }


def record_acceptance_on_registry(
    registry: dict[str, Any],
    emotion_id: str,
    report: Mapping[str, Any],
    *,
    clock: Clock = utc_now_iso,
) -> bool:
    """Evidence summary on the registry entry; the verdict slot stays empty for blind listening."""

    for entry in registry["emotions"].get(emotion_id) or []:
        if strict_equal(prop(entry, "reference_id"), prop(report, "reference_id")):
            entry["acceptance"] = {
                "verdict_by": "human",
                "human_verdict": None,
                "cues": prop(report, "cues"),
                "flags": report["evidence"]["flags"],
                "prosody_violations": prop(report, "prosody_violations"),
                "updated_at": clock(),
            }
            return True
    return False

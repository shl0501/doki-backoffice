"""Emotion axis rebuild (``--rebuild-axis``): archive, generation-aware paths/ids, re-clone prep.

Source: voice-lab/generation/rebuild.mjs. Design: pipeline-design.md §6.
"""

from typing import Any

from ._js import (
    Clock,
    coalesce,
    js_str,
    node_join,
    prop,
    strict_equal,
    to_number,
    truthy,
    utc_now_iso,
)


def _later_generation(generation: Any) -> bool:
    number = to_number(generation)
    return number == number and number > 1


def emotion_stage_dir(run_root: str, emotion_id: str, generation: Any = 1) -> str:
    """Generation 1: ``emotions/<axis>/``; from generation 2: ``emotions/<axis>/g<N>/``."""

    base = node_join(run_root, "emotions", emotion_id)
    return node_join(base, f"g{js_str(generation)}") if _later_generation(generation) else base


def emotion_clip_id(emotion_id: str, generation: Any, slot: Any, attempt: Any) -> str:
    if _later_generation(generation):
        return f"{emotion_id}-g{js_str(generation)}-s{js_str(slot)}-a{js_str(attempt)}"
    return f"{emotion_id}-s{js_str(slot)}-a{js_str(attempt)}"


def archive_emotion_record(
    state: dict[str, Any], emotion_id: str, reason: Any = None, *, clock: Clock = utc_now_iso
) -> dict[str, Any]:
    """Move the axis record into ``emotions_history`` and start the next generation empty."""

    record = prop(prop(state, "emotions"), emotion_id)
    generation = coalesce(prop(record, "generation"), 1) + (1 if truthy(record) else 0)
    if truthy(record):
        history = state.get("emotions_history")
        if history is None:
            history = state["emotions_history"] = {}
        if history.get(emotion_id) is None:
            history[emotion_id] = []
        history[emotion_id].append(
            {
                **record,
                "generation": coalesce(prop(record, "generation"), 1),
                "archived_at": clock(),
                "archive_reason": coalesce(reason, None),
            }
        )
    state["emotions"][emotion_id] = {
        "passed_clips": [],
        "attempts": [],
        "tts_used": 0,
        "reference_id": None,
        "final_gate": None,
        "generation": generation,
    }
    return {"generation": generation, "archived": truthy(record)}


def prepare_reclone(record: Any, *, min_remaining: int = 2) -> dict[str, Any]:
    """Exclude emotion-flat passed clips and reset clone/final gate, keeping collected clips."""

    if not truthy(record):
        return {"ok": False, "reason": "기록이 없다 — 이 축은 아직 만들어진 적이 없다"}
    excluded = dict.fromkeys(coalesce(prop(record, "excluded"), []))
    flat_ids = [
        attempt.get("clip")
        for attempt in coalesce(prop(record, "attempts"), [])
        if truthy(prop(attempt, "passed"))
        and strict_equal(prop(attempt, "emotion"), "flat")
        and attempt.get("clip") not in excluded
    ]
    if not flat_ids:
        return {
            "ok": False,
            "reason": "제외할 감정 flat 클립이 없다 — 재수집(--rebuild-mode 기본값)으로 가야 한다",
        }
    remaining = [
        clip
        for clip in coalesce(prop(record, "passed_clips"), [])
        if clip["id"] not in excluded and clip["id"] not in flat_ids
    ]
    if len(remaining) < min_remaining:
        return {
            "ok": False,
            "reason": (
                f"flat 제외 후 남는 클립 {len(remaining)}개 (<{js_str(min_remaining)}) "
                "— 재수집으로 가야 한다"
            ),
        }
    record["excluded"] = [*excluded, *flat_ids]
    record["reference_id"] = None
    record["final_gate"] = None
    for key in ("pending_version", "reclone_left", "abandoned"):
        record.pop(key, None)
    return {"ok": True, "excluded": flat_ids, "remaining": len(remaining)}

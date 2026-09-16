"""Per-clip human review (``emotion_loop.human_review``): pure state transitions.

Source: voice-lab/generation/clip-review.mjs. Design: pipeline-design.md §4.

Intentional change (Task 4a #1): :func:`apply_clip_decisions` validates every axis first and
only then applies, so an unknown axis or clip later in the decisions no longer leaves earlier
axes already written.
"""

from collections.abc import Mapping
from typing import Any

from ._js import Clock, coalesce, is_integer, js_str, prop, to_number, truthy, utc_now_iso
from .errors import VoiceDomainError


def _ids(value: Any) -> list[Any]:
    return list(coalesce(value, []))


def undecided_clip_ids(record: Any) -> list[Any]:
    review = prop(record, "review")
    decided = {*_ids(prop(review, "approved")), *_ids(prop(review, "rejected"))}
    return [clip["id"] for clip in _ids(prop(record, "passed_clips")) if clip["id"] not in decided]


def usable_clips(record: Any) -> list[Any]:
    """Passed clips that were not rejected (collection target and clone material)."""

    rejected = set(_ids(prop(prop(record, "review"), "rejected")))
    return [clip for clip in _ids(prop(record, "passed_clips")) if clip["id"] not in rejected]


def effective_target_clips(record: Any, loop: Mapping[str, Any]) -> Any:
    return loop["target_clips"] + coalesce(prop(prop(record, "review"), "extra_requested"), 0)


def needs_review(record: Any) -> bool:
    return len(undecided_clip_ids(record)) > 0


def _unique(values: Any) -> list[Any]:
    return list(dict.fromkeys(_ids(values)))


def apply_clip_decisions(
    state: dict[str, Any],
    decisions: Any,
    *,
    per_emotion_cap: Any = None,
    at: str | None = None,
    clock: Clock = utc_now_iso,
) -> dict[str, list[str]]:
    """Merge ``{axis: {approved, rejected, resample?}}`` into ``state.emotions.<axis>.review``.

    Rejected wins over approved, ``extra_requested`` accumulates, and the ``state.review``
    marker is cleared. Any unknown axis or clip id raises before anything is written.
    """

    if not isinstance(decisions, Mapping):
        raise VoiceDomainError(
            "클립 결정은 { <축>: { approved, rejected, resample } } 객체여야 합니다."
        )
    if not decisions:
        raise VoiceDomainError("클립 결정이 비어 있습니다.")
    decided_at = at if at is not None else clock()

    plans = []
    for axis, decision in decisions.items():
        record = prop(prop(state, "emotions"), axis)
        if not truthy(record):
            raise VoiceDomainError(f"알 수 없는 축: {axis}")
        known = {clip["id"] for clip in _ids(prop(record, "passed_clips"))}
        approved = _unique(prop(decision, "approved"))
        rejected = _unique(prop(decision, "rejected"))
        for clip_id in [*approved, *rejected]:
            if clip_id not in known:
                raise VoiceDomainError(f"{axis}에 없는 클립 id: {js_str(clip_id)}")
        resample = to_number(coalesce(prop(decision, "resample"), 0))
        if not is_integer(resample) or resample < 0 or resample > 50:
            raise VoiceDomainError(
                f"{axis}의 resample 값이 잘못되었습니다: {js_str(prop(decision, 'resample'))}"
            )
        plans.append((axis, record, approved, rejected, resample))

    applied, warnings = [], []
    for axis, record, approved, rejected, resample in plans:
        previous = coalesce(
            prop(record, "review"), {"approved": [], "rejected": [], "extra_requested": 0}
        )
        next_rejected = list(dict.fromkeys([*_ids(prop(previous, "rejected")), *rejected]))
        rejected_set = set(next_rejected)
        merged_approved = dict.fromkeys([*_ids(prop(previous, "approved")), *approved])
        record["review"] = {
            "approved": [clip_id for clip_id in merged_approved if clip_id not in rejected_set],
            "rejected": next_rejected,
            "extra_requested": coalesce(prop(previous, "extra_requested"), 0) + resample,
            "decided_at": decided_at,
        }
        applied.append(axis)
        if (
            resample > 0
            and per_emotion_cap is not None
            and coalesce(prop(record, "tts_used"), 0) >= per_emotion_cap
        ):
            warnings.append(
                f"{axis}: 추가 샘플링 {js_str(resample)}개를 요청했지만 "
                f"TTS 캡({js_str(per_emotion_cap)})이 이미 소진되었습니다 — "
                "config의 per_emotion_tts_cap을 올리고 재개해야 실제로 수집됩니다."
            )

    state.pop("review", None)
    return {"applied": applied, "warnings": warnings}

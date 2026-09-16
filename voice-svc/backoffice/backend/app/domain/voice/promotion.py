"""Neutral clone -> base promotion: marking and completion (pure state transitions).

Source: voice-lab/generation/promotion.mjs. Design: pipeline-design.md §3.
"""

from collections.abc import Mapping
from typing import Any

from ._js import UNDEFINED, Clock, coalesce, js_str, prop, truthy, utc_now_iso
from .errors import VoiceDomainError

_SNAPSHOT_FIELDS = ("base_reference_id", "centroid_path", "t_op_final", "reanchor", "ko_within")


def promotion_mode(config: Any) -> str:
    return coalesce(prop(prop(config, "base"), "promotion"), "direct")


def apply_promotion(
    state: dict[str, Any],
    *,
    neutral_reference_id: Any = None,
    at: str | None = None,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    """Snapshot the pre-promotion design and point ``base_reference_id`` at the neutral clone.
    Idempotent for the same clone; a different clone raises."""

    marked_at = at if at is not None else clock()
    if not truthy(neutral_reference_id):
        raise VoiceDomainError("승격할 중립 클론 reference_id가 없습니다.")
    design = prop(state, "design")
    promotion = prop(design, "promotion")
    if truthy(promotion):
        if promotion.get("promoted_to") != neutral_reference_id:
            raise VoiceDomainError(
                f"승격 대상이 어긋납니다: 기록 {js_str(prop(promotion, 'promoted_to'))} ≠ "
                f"현재 중립 클론 {js_str(neutral_reference_id)}"
            )
        return {"applied": False, "reason": "이미 마킹됨"}
    if not isinstance(design, Mapping):
        raise TypeError("Cannot read properties of state.design")
    design["pre_promotion"] = {
        name: design[name] for name in _SNAPSHOT_FIELDS if prop(design, name) is not UNDEFINED
    }
    source = prop(design, "base_reference_id")
    design["base_reference_id"] = neutral_reference_id
    design["promotion"] = {"done": False, "promoted_to": neutral_reference_id, "at": marked_at}
    if source is not UNDEFINED:
        design["promotion"] = {
            "done": False,
            "source": source,
            "promoted_to": neutral_reference_id,
            "at": marked_at,
        }
    return {"applied": True}


def complete_promotion(state: Mapping[str, Any]) -> dict[str, Any]:
    """Only after the promoted base's centroid and re-anchoring succeeded."""

    promotion = prop(prop(state, "design"), "promotion")
    if not truthy(promotion):
        raise VoiceDomainError("승격 마킹 없이 완료할 수 없습니다.")
    promotion["done"] = True
    return promotion


def promotion_blocks_axis(state: Any, config: Any, axis_id: str) -> bool:
    """In ``neutral_clone`` mode every non-neutral axis waits for the promotion to finish."""

    if promotion_mode(config) != "neutral_clone":
        return False
    if axis_id == "neutral":
        return False
    return not truthy(prop(prop(prop(state, "design"), "promotion"), "done"))

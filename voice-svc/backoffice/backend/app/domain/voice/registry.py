"""Emotion voice model registry document: versioning, composite score, per-emotion pruning.

Source: voice-lab/lib/registry.mjs (pure document functions). The HTTP-backed store and
``protectedReferenceIds`` move onto ``voice_ledger_repository`` (Task 6); the store's change
detection is kept here as :func:`registry_patches`. Pruning policy: pipeline-design.md §9.
"""

from collections.abc import Mapping
from typing import Any

from ._js import (
    UNDEFINED,
    Clock,
    coalesce,
    js_max,
    js_str,
    js_trim,
    json_stringify,
    prop,
    strict_equal,
    truthy,
    utc_now_iso,
)
from .errors import VoiceDomainError

MAX_ACTIVE_PER_EMOTION = 5

PATCHABLE = ["active", "notes", "gate", "stress", "battery", "acceptance"]


def voice_actor_name_for(config: Any) -> str:
    name = prop(config, "voice_actor_name")
    if not isinstance(name, str) or not js_trim(name):
        raise VoiceDomainError(
            "config.voice_actor_name이 없습니다 — "
            "제작 이력이 달릴 원장의 성우 이름을 설정이 명시합니다."
        )
    return js_trim(name)


def set_name_for(config: Any) -> str:
    name = prop(config, "set_name")
    if not isinstance(name, str) or not name:
        raise VoiceDomainError(
            "config.set_name이 없습니다 — "
            "세트 이름은 설정이 명시합니다(파일명에서 유추하지 않습니다)."
        )
    return name


def _models(registry: Mapping[str, Any], emotion_id: str) -> list[dict[str, Any]]:
    return coalesce(registry["emotions"].get(emotion_id), [])


def active_models(registry: Mapping[str, Any], emotion_id: str) -> list[dict[str, Any]]:
    return [model for model in _models(registry, emotion_id) if truthy(prop(model, "active"))]


def next_version(registry: Mapping[str, Any], emotion_id: str) -> Any:
    versions = [prop(model, "version") for model in _models(registry, emotion_id)]
    return js_max(versions) + 1 if versions else 1


def add_model(
    registry: dict[str, Any],
    emotion_id: str,
    fields: Mapping[str, Any],
    *,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    if registry["emotions"].get(emotion_id) is None:
        registry["emotions"][emotion_id] = []
    registry["emotions"][emotion_id].append(
        {
            "version": prop(fields, "version"),
            "reference_id": prop(fields, "reference_id"),
            "title": prop(fields, "title"),
            "created_at": clock(),
            "gate": coalesce(prop(fields, "gate"), None),
            "battery": None,
            "active": True,
            "notes": coalesce(prop(fields, "notes"), None),
        }
    )
    return registry


def _find(registry: Mapping[str, Any], emotion_id: str, reference_id: Any) -> dict[str, Any] | None:
    for model in _models(registry, emotion_id):
        if strict_equal(prop(model, "reference_id"), reference_id):
            return model
    return None


def update_battery(
    registry: dict[str, Any],
    emotion_id: str,
    reference_id: Any,
    battery: Mapping[str, Any],
    *,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    model = _find(registry, emotion_id, reference_id)
    if model is not None:
        model["battery"] = {
            **coalesce(prop(model, "battery"), {}),
            **battery,
            "updated_at": clock(),
        }
    return registry


def composite_score(model: Mapping[str, Any]) -> float:
    """speaker consistency (battery mean, else gate mean, else 0) - 2 x prosody violation rate."""

    battery = prop(model, "battery")
    speaker = coalesce(
        prop(battery, "speaker_mean"), coalesce(prop(prop(model, "gate"), "mean"), 0)
    )
    judged = coalesce(prop(battery, "judged"), 0)
    violations = coalesce(prop(battery, "prosody_violations"), 0)
    rate = violations / judged if judged > 0 else 0
    return speaker - 2 * rate


def prune_candidates(
    registry: Mapping[str, Any],
    emotion_id: str,
    *,
    keep: int = MAX_ACTIVE_PER_EMOTION,
    protected_id: Any = UNDEFINED,
) -> list[dict[str, Any]]:
    """Lowest composite scores beyond ``keep`` active models (stable on ties), minus protected."""

    active = active_models(registry, emotion_id)
    if len(active) <= keep:
        return []
    candidates = [m for m in active if not strict_equal(prop(m, "reference_id"), protected_id)]
    return sorted(candidates, key=composite_score)[: len(active) - keep]


def mark_inactive(
    registry: dict[str, Any],
    emotion_id: str,
    reference_id: Any,
    reason: Any,
    *,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    model = _find(registry, emotion_id, reference_id)
    if model is not None:
        model["active"] = False
        model["deleted_at"] = clock()
        model["notes"] = " | ".join(js_str(v) for v in (prop(model, "notes"), reason) if truthy(v))
    return registry


def best_active(registry: Mapping[str, Any], emotion_id: str) -> dict[str, Any] | None:
    active = active_models(registry, emotion_id)
    if not active:
        return None
    return sorted(active, key=composite_score, reverse=True)[0]


def _same(a: Any, b: Any) -> bool:
    return json_stringify(coalesce(a, None)) == json_stringify(coalesce(b, None))


def registry_patches(
    snapshot: Mapping[str, Any] | None, registry: Mapping[str, Any]
) -> list[tuple[Any, dict]]:
    """Ledger PATCHes for models that already have an id (new rows are the runner's job).

    Only :data:`PATCHABLE` fields that changed since ``snapshot`` are sent; when ``active`` turns
    false the ``reason`` is the last ``" | "`` segment of ``notes`` (what ``mark_inactive`` adds).
    """

    before = snapshot if snapshot is not None else {"emotions": {}}
    patches = []
    for emotion, models in coalesce(prop(registry, "emotions"), {}).items():
        previous = coalesce(prop(prop(before, "emotions"), emotion), [])
        for model in models or []:
            if not truthy(prop(model, "id")):
                continue
            old = next((entry for entry in previous if prop(entry, "id") == model["id"]), {})
            patch = {
                field: coalesce(prop(model, field), None)
                for field in PATCHABLE
                if not _same(prop(old, field), prop(model, field))
            }
            if not patch:
                continue
            notes = prop(model, "notes")
            if patch.get("active") is False and isinstance(notes, str):
                patch["reason"] = notes.split(" | ")[-1]
            patches.append((model["id"], patch))
    return patches

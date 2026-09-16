"""Input checks and the publish body for the voice ledger (pure parts of ``pg-voices.mjs``)."""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.api.errors import ApiError
from app.domain.js_values import coalesce, js_length, js_string, js_trim, js_truthy

UUID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
EMOTION_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE)
REVIEW_STATUSES = ("pending", "approved", "rejected")
REMOTE_PUBLICATION_STATUSES = ("active", "inactive")


def is_uuid_text(value: Any) -> bool:
    """``UUID.test(String(value))``."""

    return UUID_PATTERN.fullmatch(js_string(value)) is not None


def uuid_value(value: Any, field: str) -> str:
    if not isinstance(value, str) or UUID_PATTERN.fullmatch(value) is None:
        raise ApiError(400, f"{field} must be a UUID")
    return value.lower()


def required_text(value: Any, field: str, max_length: int = 256) -> str:
    trimmed = js_trim(value) if isinstance(value, str) else ""
    if not trimmed or js_length(trimmed) > max_length:
        raise ApiError(400, f"{field} must be a non-empty string up to {max_length} characters")
    return trimmed


def string_array(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ApiError(400, f"{field} must be a string array")
    return value


def build_payload(
    *,
    voice: Mapping[str, Any],
    baseline: Mapping[str, Any],
    emotions: Sequence[Mapping[str, Any]],
    publication_id: str,
    draft: Mapping[str, Any],
    published_by: Any,
) -> dict[str, Any]:
    """Publish body for the product API; it is also the published snapshot."""

    payload: dict[str, Any] = {
        "name": voice.get("name"),
        "baseline": {
            "id": baseline.get("id"),
            "version": baseline.get("version"),
            "provider": baseline.get("provider"),
            "provider_reference_id": baseline.get("provider_reference_id"),
        },
        "emotions": [],
        "source": {
            "publication_id": publication_id,
            "draft_id": draft.get("id"),
            "draft_revision": draft.get("revision"),
        },
    }
    for row in emotions:
        entry: dict[str, Any] = {
            "emotion": row.get("emotion"),
            "display_name": row.get("display_name"),
            "voice_description": row.get("voice_description"),
            "labels": coalesce(row.get("labels"), []),
            "best_for": coalesce(row.get("best_for"), []),
            "avoid_for": coalesce(row.get("avoid_for"), []),
            "default_cues": coalesce(row.get("default_cues"), []),
        }
        if js_truthy(row.get("prosody")):
            entry["prosody"] = row["prosody"]
        entry["model"] = {
            "id": row.get("model_id"),
            "version": row.get("model_version"),
            "provider": row.get("model_provider"),
            "provider_reference_id": row.get("model_reference_id"),
        }
        payload["emotions"].append(entry)
    if js_truthy(published_by):
        payload["published_by"] = published_by
    return payload

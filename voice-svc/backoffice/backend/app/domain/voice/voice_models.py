"""Ledger emotion-model rows <-> registry document.

Source: voice-lab/lib/internal/voice-models.mjs.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from ._js import coalesce, js_str, prop, truthy
from .errors import VoiceDomainError

EPOCH_ISO = "1970-01-01T00:00:00.000Z"


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        moment = value.astimezone(UTC) if value.tzinfo else value
        return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"
    return value


def to_registry_model(row: Mapping[str, Any]) -> dict[str, Any]:
    model = {
        "id": coalesce(prop(row, "id"), None),
        "version": prop(row, "version"),
        "reference_id": prop(row, "reference_id"),
        "title": coalesce(prop(row, "title"), None),
        "created_at": _iso(prop(row, "created_at")),
        "gate": coalesce(prop(row, "gate"), None),
        "battery": coalesce(prop(row, "battery"), None),
        "active": prop(row, "active"),
        "notes": coalesce(prop(row, "notes"), None),
    }
    if truthy(prop(row, "stress")):
        model["stress"] = row["stress"]
    if truthy(prop(row, "acceptance")):
        model["acceptance"] = row["acceptance"]
    if truthy(prop(row, "retired_at")):
        model["deleted_at"] = _iso(row["retired_at"])
    return model


def to_registry_doc(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    emotions: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        emotions.setdefault(row["emotion"], []).append(to_registry_model(row))
    for models in emotions.values():
        models.sort(key=lambda model: model["version"])
    return {"version": 1, "emotions": emotions}


def to_model_rows(doc: Any) -> list[dict[str, Any]]:
    rows = []
    for emotion, models in coalesce(prop(doc, "emotions"), {}).items():
        for model in models or []:
            if not truthy(prop(model, "reference_id")):
                raise VoiceDomainError(
                    f"{emotion} v{js_str(prop(model, 'version'))}에 reference_id가 없습니다."
                )
            rows.append(
                {
                    "id": coalesce(prop(model, "id"), None),
                    "emotion": emotion,
                    "version": prop(model, "version"),
                    "reference_id": model["reference_id"],
                    "title": coalesce(prop(model, "title"), None),
                    "created_at": coalesce(prop(model, "created_at"), EPOCH_ISO),
                    "active": prop(model, "active") is not False,
                    "retired_at": coalesce(prop(model, "deleted_at"), None),
                    "notes": coalesce(prop(model, "notes"), None),
                    "gate": coalesce(prop(model, "gate"), None),
                    "stress": coalesce(prop(model, "stress"), None),
                    "battery": coalesce(prop(model, "battery"), None),
                    "acceptance": coalesce(prop(model, "acceptance"), None),
                }
            )
    return rows

"""Emotion script lines — the admin face of the per-language pools Stage 3 reads.

Thin: validation is ``app.db.emotion_script_rules``, storage is ``EmotionScriptsRepository``.
Every write re-reads the sibling lines of the same (language, kind, emotion) so duplicates and
held-out overlaps are refused with the lint rule's own wording, and near-duplicates come back
as ``warnings`` for the screen.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from app.api.errors import ApiError
from app.db.emotion_script_rules import (
    RULES,
    check_siblings,
    is_tagged,
    validate_emotion,
    validate_enabled,
    validate_kind,
    validate_language,
    validate_position,
    validate_script_line,
)
from app.domain.voice.emotion_map import EMOTIONS, LAB_CUES

LINE_NOT_FOUND = "대본 줄이 없습니다."
# The final gate reads this many validation lines (emotion_loop.GATE_CLIP_LIMIT).
GATE_LINES = 4


def _public(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**row, "tagged": is_tagged(row["text"])}


async def list_lines(repo: Any, language: Any) -> list[dict[str, Any]]:
    rows = await repo.list_lines(validate_language(language))
    return [_public(row) for row in rows]


async def catalog(repo: Any) -> dict[str, Any]:
    return {
        "languages": await repo.catalog(),
        "emotions": [{"id": e["id"], "label_ko": e["label_ko"]} for e in EMOTIONS],
        "cues": list(LAB_CUES),
        "rules": {**RULES, "gate_lines": GATE_LINES},
    }


async def _siblings_and_held_out(
    repo: Any, language: str, kind: str, emotion: str | None
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    siblings = await repo.list_lines(language, kind=kind, emotion=emotion)
    held_out = await repo.list_lines(language, kind="validation") if kind == "emotion" else []
    return siblings, held_out


async def create_line(repo: Any, body: Mapping[str, Any] | None) -> dict[str, Any]:
    body = body or {}
    language = validate_language(body.get("language"))
    kind = validate_kind(body.get("kind"))
    emotion = validate_emotion(body.get("emotion"), kind)
    checked = validate_script_line(body.get("text"), kind=kind, language=language)
    siblings, held_out = await _siblings_and_held_out(repo, language, kind, emotion)
    warnings = [
        *checked["warnings"],
        *check_siblings(checked["text"], siblings, kind=kind, held_out=held_out),
    ]
    row = await repo.create(
        {
            "id": str(uuid.uuid4()),
            "language": language,
            "kind": kind,
            "emotion": emotion,
            "text": checked["text"],
            "position": validate_position(body.get("position")),
            "enabled": validate_enabled(body.get("enabled")),
        }
    )
    return {"line": _public(row), "warnings": warnings}


async def update_line(repo: Any, line_id: str, body: Mapping[str, Any] | None) -> dict[str, Any]:
    body = body or {}
    current = await repo.get(line_id)
    if current is None:
        raise ApiError(404, LINE_NOT_FOUND)
    warnings: list[dict[str, Any]] = []
    text = None
    if "text" in body:
        checked = validate_script_line(
            body.get("text"), kind=current["kind"], language=current["language"]
        )
        text = checked["text"]
        siblings, held_out = await _siblings_and_held_out(
            repo, current["language"], current["kind"], current["emotion"]
        )
        warnings = [
            *checked["warnings"],
            *check_siblings(
                text, siblings, kind=current["kind"], held_out=held_out, exclude_id=line_id
            ),
        ]
    position = validate_position(body.get("position")) if "position" in body else None
    enabled = validate_enabled(body.get("enabled")) if "enabled" in body else None
    if text is None and position is None and enabled is None:
        raise ApiError(400, "text, position, enabled 중 하나는 있어야 합니다")
    row = await repo.update(line_id, text=text, position=position, enabled=enabled)
    if row is None:
        raise ApiError(404, LINE_NOT_FOUND)
    return {"line": _public(row), "warnings": warnings}


async def delete_line(repo: Any, line_id: str) -> None:
    if not await repo.delete(line_id):
        raise ApiError(404, LINE_NOT_FOUND)

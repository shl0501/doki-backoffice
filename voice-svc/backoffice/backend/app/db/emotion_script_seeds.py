"""Load an emotion script seed (``resources/voice/seed-data/emotion-scripts/<language>.json``).

One transaction per load. Each line is looked up by its natural key ``(language, kind, emotion,
text)``: present rows are verified (position and enabled belong to the admin and are not
compared), missing rows are inserted with a content-derived UUID so every environment ends up
with the same ids. The array index becomes ``position``, which is what keeps old 1ai/3ai runs
resumable: index 0 is the former signature line.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.db.session import Executor, Query

SEED_NAMESPACE = uuid.NAMESPACE_URL


@dataclass(frozen=True)
class ScriptSeedBundle:
    file: str
    config: dict[str, Any]


def seed_line_id(language: str, kind: str, emotion: str | None, text: str) -> str:
    return str(
        uuid.uuid5(SEED_NAMESPACE, f"emotion-script/{language}/{kind}/{emotion or '-'}/{text}")
    )


def seed_lines(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows a bundle stands for, in position order: validation, design presets, each emotion."""

    language = config["language"]
    lines = [
        {"language": language, "kind": "validation", "emotion": None, "text": text, "position": i}
        for i, text in enumerate(config.get("validation") or [])
    ]
    lines.extend(
        {"language": language, "kind": "design", "emotion": None, "text": text, "position": i}
        for i, text in enumerate(config.get("design") or [])
    )
    for emotion, texts in (config.get("emotions") or {}).items():
        lines.extend(
            {
                "language": language,
                "kind": "emotion",
                "emotion": emotion,
                "text": text,
                "position": i,
            }
            for i, text in enumerate(texts)
        )
    for line in lines:
        line["id"] = seed_line_id(language, line["kind"], line["emotion"], line["text"])
    return lines


async def _seed_bundle(tx: Query, bundle: ScriptSeedBundle) -> dict[str, Any]:
    inserted = verified = 0
    for line in seed_lines(bundle.config):
        found = await tx(
            "select id from emotion_script_lines "
            "where language = :language and kind = :kind "
            "and emotion is not distinct from CAST(:emotion AS text) and text = :text for update",
            {
                "language": line["language"],
                "kind": line["kind"],
                "emotion": line["emotion"],
                "text": line["text"],
            },
        )
        if found:
            verified += 1
            continue
        await tx(
            "insert into emotion_script_lines "
            "(id, language, kind, emotion, text, position, enabled) "
            "values (:id, :language, :kind, :emotion, :text, :position, true)",
            {key: line[key] for key in ("id", "language", "kind", "emotion", "text", "position")},
        )
        inserted += 1
    return {
        "file": bundle.file,
        "language": bundle.config["language"],
        "inserted": inserted,
        "verified": verified,
    }


async def seed_emotion_script_bundles(
    db: Executor, bundles: Sequence[ScriptSeedBundle]
) -> list[dict[str, Any]]:
    async def work(tx: Query) -> list[dict[str, Any]]:
        return [await _seed_bundle(tx, bundle) for bundle in bundles]

    return await db.transaction(work)

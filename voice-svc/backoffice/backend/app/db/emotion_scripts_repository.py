"""Emotion script lines (``emotion_script_lines``) — the per-language pools Stage 3 reads.

The repository only stores; the line rules (length, tags, duplicates) live in
``app.db.emotion_script_rules`` and the service. Schema: ``app/db/schema/emotion-scripts.sql``;
design: ``docs/DB-SCHEMA.md`` §7.
"""

from collections.abc import Mapping
from typing import Any

from app.api.errors import ApiError
from app.db.params import bool_param, int_param
from app.db.session import Executor, Row, sqlstate

UNIQUE_VIOLATION = "23505"
_COLUMNS = "id, language, kind, emotion, text, position, enabled, created_at, updated_at"
_ORDER = "order by kind desc, emotion nulls first, position, created_at, id"
DUPLICATE_LINE = "같은 줄이 이미 있습니다."


class EmotionScriptsRepository:
    def __init__(self, db: Executor) -> None:
        self._db = db

    async def list_lines(
        self, language: str, *, kind: str | None = None, emotion: str | None = None
    ) -> list[Row]:
        return await self._db.query(
            f"select {_COLUMNS} from emotion_script_lines "
            "where language = :language "
            "and (CAST(:kind AS text) is null or kind = CAST(:kind AS text)) "
            "and (CAST(:emotion AS text) is null or emotion = CAST(:emotion AS text)) "
            f"{_ORDER}",
            {"language": language, "kind": kind, "emotion": emotion},
        )

    async def get(self, line_id: str) -> Row | None:
        rows = await self._db.query(
            f"select {_COLUMNS} from emotion_script_lines where id = :id", {"id": line_id}
        )
        return rows[0] if rows else None

    async def create(self, row: Mapping[str, Any]) -> Row:
        try:
            rows = await self._db.query(
                "insert into emotion_script_lines "
                "(id, language, kind, emotion, text, position, enabled) "
                "values (:id, :language, :kind, :emotion, :text, :position, :enabled) "
                f"returning {_COLUMNS}",
                {
                    "id": row["id"],
                    "language": row["language"],
                    "kind": row["kind"],
                    "emotion": row.get("emotion"),
                    "text": row["text"],
                    "position": int_param(row.get("position", 0)),
                    "enabled": bool_param(row.get("enabled", True)),
                },
            )
        except ApiError:
            raise
        except Exception as error:
            if sqlstate(error) == UNIQUE_VIOLATION:
                raise ApiError(409, DUPLICATE_LINE) from None
            raise
        return rows[0]

    async def update(
        self,
        line_id: str,
        *,
        text: str | None = None,
        position: int | None = None,
        enabled: bool | None = None,
    ) -> Row | None:
        """Change any of text/position/enabled; ``None`` keeps a field. ``None`` result: no row."""

        try:
            rows = await self._db.query(
                "update emotion_script_lines set "
                "text = coalesce(CAST(:text AS text), text), "
                "position = coalesce(CAST(:position AS int), position), "
                "enabled = coalesce(CAST(:enabled AS boolean), enabled), "
                "updated_at = now() "
                f"where id = :id returning {_COLUMNS}",
                {"id": line_id, "text": text, "position": position, "enabled": enabled},
            )
        except ApiError:
            raise
        except Exception as error:
            if sqlstate(error) == UNIQUE_VIOLATION:
                raise ApiError(409, DUPLICATE_LINE) from None
            raise
        return rows[0] if rows else None

    async def delete(self, line_id: str) -> bool:
        rows = await self._db.query(
            "delete from emotion_script_lines where id = :id returning id", {"id": line_id}
        )
        return bool(rows)

    async def pools(self, language: str) -> dict[str, Any]:
        """Enabled lines in pool order: ``{"emotions": {emotion: [text…]}, "validation": [text…]}``.

        Shared by the pipeline (Stage 3 snapshot) and the worker preflight, so both see the same
        pool for the same language.
        """

        rows = await self._db.query(
            "select kind, emotion, text from emotion_script_lines "
            "where language = :language and enabled and kind in ('emotion', 'validation') "
            "order by kind, emotion, position, created_at, id",
            {"language": language},
        )
        emotions: dict[str, list[str]] = {}
        validation: list[str] = []
        for row in rows:
            if row["kind"] == "validation":
                validation.append(row["text"])
            else:
                emotions.setdefault(row["emotion"], []).append(row["text"])
        return {"emotions": emotions, "validation": validation}

    async def design_scripts(self, language: str) -> list[str]:
        """Enabled voice-design reference presets for a language, in position order."""

        rows = await self._db.query(
            "select text from emotion_script_lines "
            "where language = :language and kind = 'design' and enabled "
            "order by position, created_at, id",
            {"language": language},
        )
        return [row["text"] for row in rows]

    async def catalog(self) -> list[Row]:
        """One row per language: how many lines exist and how many emotions are covered."""

        return await self._db.query(
            "select language, "
            "count(*) filter (where kind = 'emotion')::int as emotion_lines, "
            "count(*) filter (where kind = 'emotion' and enabled)::int as emotion_enabled, "
            "count(*) filter (where kind = 'validation')::int as validation_lines, "
            "count(*) filter (where kind = 'validation' and enabled)::int as validation_enabled, "
            "count(*) filter (where kind = 'design')::int as design_lines, "
            "count(*) filter (where kind = 'design' and enabled)::int as design_enabled, "
            "count(distinct emotion) filter (where kind = 'emotion' and enabled)::int "
            "as emotions_covered "
            "from emotion_script_lines group by language order by language"
        )

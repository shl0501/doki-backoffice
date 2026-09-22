"""Voice design sessions (``voice_designs``) — the screen's own voice-design → clone → baseline.

The repository only stores; the rules (round cap, one clone, two-phase record) live in
``app.services.voice_design``. Every write that moves the status is guarded in SQL
(``where status = 'open'`` and the expected round count) so two tabs cannot both append a round or
both clone. Schema: ``app/db/schema/voice-ledger.sql``; design: ``docs/DB-SCHEMA.md`` §6.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from app.db.params import int_param, json_param, text_param
from app.db.session import Executor, Row

_COLUMNS = (
    "id, voice_id, instruction, language, reference_text, seed, status, rounds, candidates, "
    "selected, provider_reference_id, baseline_id, created_by, created_at, updated_at"
)


class VoiceDesignsRepository:
    def __init__(self, db: Executor) -> None:
        self._db = db

    async def create(self, row: Mapping[str, Any]) -> Row:
        rows = await self._db.query(
            "insert into voice_designs "
            "(id, voice_id, instruction, language, reference_text, seed, created_by) "
            "values (:id, :voice_id, :instruction, :language, :reference_text, :seed, :created_by) "
            f"returning {_COLUMNS}",
            {
                "id": row["id"],
                "voice_id": row.get("voice_id"),
                "instruction": row["instruction"],
                "language": row["language"],
                "reference_text": text_param(row.get("reference_text")),
                "seed": int_param(row["seed"]),
                "created_by": text_param(row.get("created_by")),
            },
        )
        return rows[0]

    async def get(self, design_id: str) -> Row | None:
        rows = await self._db.query(
            f"select {_COLUMNS} from voice_designs where id = :id", {"id": design_id}
        )
        return rows[0] if rows else None

    async def list(
        self, *, voice_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[Row]:
        return await self._db.query(
            f"select {_COLUMNS} from voice_designs "
            "where (CAST(:voice_id AS uuid) is null or voice_id = CAST(:voice_id AS uuid)) "
            "and (CAST(:status AS text) is null or status = CAST(:status AS text)) "
            "order by created_at desc limit :limit",
            {"voice_id": voice_id, "status": status, "limit": limit},
        )

    async def append_round(
        self, design_id: str, *, expected_rounds: int, candidates: Sequence[Mapping[str, Any]]
    ) -> Row | None:
        """Add one round's candidates. ``None`` when the session moved on meanwhile."""

        rows = await self._db.query(
            "update voice_designs set rounds = rounds + 1, "
            "candidates = candidates || CAST(:candidates AS jsonb), updated_at = now() "
            "where id = :id and status = 'open' and rounds = :expected "
            f"returning {_COLUMNS}",
            {
                "id": design_id,
                "expected": expected_rounds,
                "candidates": json_param(list(candidates)),
            },
        )
        return rows[0] if rows else None

    async def record_clone(
        self, design_id: str, *, selected: Mapping[str, Any], provider_reference_id: str
    ) -> Row | None:
        """Phase 1: the Fish model exists. Written before the ledger so a retry never re-clones."""

        rows = await self._db.query(
            "update voice_designs set selected = CAST(:selected AS jsonb), "
            "provider_reference_id = :reference_id, updated_at = now() "
            "where id = :id and status = 'open' and provider_reference_id is null "
            f"returning {_COLUMNS}",
            {
                "id": design_id,
                "selected": json_param(dict(selected)),
                "reference_id": provider_reference_id,
            },
        )
        return rows[0] if rows else None

    async def complete(self, design_id: str, *, voice_id: str, baseline_id: str) -> Row | None:
        """Phase 2: the baseline is in the ledger."""

        rows = await self._db.query(
            "update voice_designs set status = 'cloned', voice_id = :voice_id, "
            "baseline_id = :baseline_id, updated_at = now() "
            f"where id = :id and status = 'open' returning {_COLUMNS}",
            {"id": design_id, "voice_id": voice_id, "baseline_id": baseline_id},
        )
        return rows[0] if rows else None

    async def discard(self, design_id: str) -> Row | None:
        rows = await self._db.query(
            "update voice_designs set status = 'discarded', updated_at = now() "
            "where id = :id and status = 'open' and provider_reference_id is null "
            f"returning {_COLUMNS}",
            {"id": design_id},
        )
        return rows[0] if rows else None

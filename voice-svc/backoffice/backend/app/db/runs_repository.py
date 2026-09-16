"""Run catalog reads and writes (runs half of ``backoffice/backend/store/pg-catalog.mjs``).

Evaluator-facing clips come only from the ``runs_blind`` view, which has no ``condition`` or
``profile_id``. Schema: ``app/db/schema``; design: ``docs/DB-SCHEMA.md`` §1–§4.
"""

import datetime as dt
import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from app.api.errors import ApiError
from app.db.params import (
    bool_param,
    float_param,
    int_param,
    json_param,
    text_array_param,
    text_param,
    timestamp_param,
)
from app.db.session import Executor, Row
from app.domain.js_values import coalesce, js_truthy, obj_get
from app.storage.keys import (
    call_audio_key,
    content_type_or_default,
    is_unsafe_object_name,
    run_output_key,
)
from app.storage.object_store import ObjectStore

CALL_NOT_FOUND = "call not found"
UNSAFE_OUTPUT_NAME = "산출물 이름에 경로 문자를 쓸 수 없습니다."


def _ts(column: str) -> str:
    """Bind a timestamp as text and let PostgreSQL parse it, as node-postgres did."""

    return f"CAST(CAST(:{column} AS text) AS timestamptz)"


def js_now_iso() -> str:
    """``new Date().toISOString()``."""

    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


_UPSERT_RUN = f"""
insert into runs (id,kind,schema_version,started_at,finished_at,status,character_id,profile_file,
                  voice_snapshot,model,temperature,top_p,repetitions,baseline_profile_id,
                  planned_fish_calls,generated_script,script_brief,generator,classifier,voice_matching)
values (:id,:kind,:schema_version,{_ts("started_at")},{_ts("finished_at")},:status,:character_id,
        :profile_file,:voice_snapshot,:model,:temperature,:top_p,:repetitions,:baseline_profile_id,
        :planned_fish_calls,:generated_script,:script_brief,:generator,:classifier,:voice_matching)
on conflict (id) do update set finished_at=excluded.finished_at,status=excluded.status,
  voice_snapshot=excluded.voice_snapshot,generator=excluded.generator,
  classifier=excluded.classifier,voice_matching=excluded.voice_matching
"""

_UPSERT_LINE = """
insert into run_lines
  (run_id,line_index,text,annotated_text,selected_profile_id,primary_emotion,intensity,cues,reason)
values
  (:run_id,:line_index,:text,:annotated_text,:selected_profile_id,:primary_emotion,:intensity,:cues,:reason)
on conflict (run_id,line_index) do update set
  text=excluded.text,annotated_text=excluded.annotated_text,
  selected_profile_id=excluded.selected_profile_id,primary_emotion=excluded.primary_emotion,
  intensity=excluded.intensity,cues=excluded.cues,reason=excluded.reason
"""

_UPSERT_CALL = f"""
insert into run_calls (run_id,repetition,letter,line_index,condition,profile_id,status,object_key,
                       audio_asset_id,error,started_at,request,bytes,sha256,content_type,headers_ms,
                       first_audio_ms,total_ms,chunk_count,probe)
values (:run_id,:repetition,:letter,:line_index,:condition,:profile_id,:status,:object_key,
        :audio_asset_id,:error,{_ts("started_at")},:request,:bytes,:sha256,:content_type,:headers_ms,
        :first_audio_ms,:total_ms,:chunk_count,:probe)
on conflict (run_id,repetition,letter,line_index) do update set
  condition=excluded.condition,profile_id=excluded.profile_id,status=excluded.status,
  object_key=coalesce(excluded.object_key,run_calls.object_key),
  audio_asset_id=coalesce(excluded.audio_asset_id,run_calls.audio_asset_id),error=excluded.error,
  started_at=excluded.started_at,request=excluded.request,bytes=coalesce(excluded.bytes,run_calls.bytes),
  sha256=excluded.sha256,content_type=coalesce(excluded.content_type,run_calls.content_type),
  headers_ms=excluded.headers_ms,first_audio_ms=excluded.first_audio_ms,
  total_ms=excluded.total_ms,chunk_count=excluded.chunk_count,probe=excluded.probe
"""

_CALL_WHERE = (
    "run_id=:run_id and repetition=:repetition and letter=:letter and line_index=:line_index"
)


class RunsRepository:
    # Storage engine name reported by GET /health.
    engine = "pg"

    def __init__(self, db: Executor, objects: ObjectStore) -> None:
        self._db = db
        self._objects = objects

    # ── reads ───────────────────────────────────────────────────────────────

    async def list_runs(self, *, kind: str | None = None, limit: int = 50) -> list[Row]:
        where = "where kind = :kind" if kind else ""
        params: dict[str, Any] = {"limit": int_param(limit)}
        if kind:
            params["kind"] = text_param(kind)
        return await self._db.query(
            "select id, kind, status, started_at, finished_at, character_id, model, repetitions, "
            f"planned_fish_calls from runs {where} order by started_at desc limit :limit",
            params,
        )

    async def get_run(self, run_id: str) -> Row | None:
        rows = await self._db.query("select * from runs where id = :run_id", {"run_id": run_id})
        return rows[0] if rows else None

    async def get_lines(self, run_id: str) -> list[Row]:
        return await self._db.query(
            "select * from run_lines where run_id = :run_id order by line_index", {"run_id": run_id}
        )

    async def get_calls(self, run_id: str) -> list[Row]:
        return await self._db.query(
            "select * from run_calls where run_id = :run_id "
            "order by repetition, line_index, letter",
            {"run_id": run_id},
        )

    async def get_outputs(self, run_id: str) -> list[Row]:
        return await self._db.query(
            "select * from run_outputs where run_id = :run_id order by name", {"run_id": run_id}
        )

    async def get_blind(self, run_id: str) -> list[Row]:
        """Evaluator clips — only the ``runs_blind`` view (no condition, no profile_id)."""

        return await self._db.query(
            "select * from runs_blind where run_id = :run_id order by repetition, line_index, "
            "letter",
            {"run_id": run_id},
        )

    async def get_answer_key(self, run_id: str) -> list[dict[str, Any]]:
        rows = await self._db.query(
            "select repetition, letter_a, letter_b from run_blind_mappings where run_id = :run_id "
            "order by repetition",
            {"run_id": run_id},
        )
        return [
            {"repetition": r["repetition"], "A": r["letter_a"], "B": r["letter_b"]} for r in rows
        ]

    async def get_scores(self, run_id: str) -> dict[str, list[Row]]:
        speaker, prosody = await self._db.query_many(
            (
                "select * from run_speaker_scores where run_id = :run_id order by clip_id",
                {"run_id": run_id},
            ),
            (
                "select * from run_prosody_segments where run_id = :run_id order by clip_id",
                {"run_id": run_id},
            ),
        )
        return {"speaker": speaker, "prosody": prosody}

    async def export_run(self, run_id: str) -> dict[str, Any] | None:
        """Non-blind bundle (run, lines, calls, outputs); ``None`` when the run does not exist."""

        run = await self.get_run(run_id)
        if run is None:
            return None
        lines, calls, outputs = await self._db.query_many(
            (
                "select * from run_lines where run_id = :run_id order by line_index",
                {"run_id": run_id},
            ),
            (
                "select * from run_calls where run_id = :run_id "
                "order by repetition, line_index, letter",
                {"run_id": run_id},
            ),
            ("select * from run_outputs where run_id = :run_id order by name", {"run_id": run_id}),
        )
        return {"run": run, "lines": lines, "calls": calls, "outputs": outputs}

    # ── writes ──────────────────────────────────────────────────────────────

    async def save_evaluations(self, run_id: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """Blind score upsert: re-scoring the same (repetition, letter, criterion) overwrites."""

        for row in rows:
            await self._db.query(
                "insert into run_evaluations (run_id, repetition, letter, criterion, score, notes) "
                "values (:run_id,:repetition,:letter,:criterion,:score,:notes) "
                "on conflict (run_id, repetition, letter, criterion) do update "
                "set score = excluded.score, notes = excluded.notes",
                {
                    "run_id": run_id,
                    "repetition": int_param(obj_get(row, "repetition")),
                    "letter": text_param(obj_get(row, "letter")),
                    "criterion": text_param(obj_get(row, "criterion")),
                    "score": int_param(obj_get(row, "score")),
                    "notes": text_param(obj_get(row, "notes")),
                },
            )

    async def upsert_run(self, run_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        run = obj_get(body, "run") or {}
        lines = obj_get(body, "lines") or []
        await self._db.query(
            _UPSERT_RUN,
            {
                "id": run_id,
                "kind": text_param(coalesce(obj_get(run, "kind"), "batch_ab")),
                "schema_version": int_param(
                    coalesce(obj_get(run, "version"), obj_get(run, "schema_version"), 2)
                ),
                "started_at": timestamp_param(obj_get(run, "started_at")),
                "finished_at": timestamp_param(obj_get(run, "finished_at")),
                "status": text_param(obj_get(run, "status")),
                "character_id": text_param(
                    coalesce(obj_get(run, "character_id"), obj_get(run, "voice_set"))
                ),
                "profile_file": text_param(obj_get(run, "profile_file")),
                "voice_snapshot": json_param(obj_get(body, "voice_snapshot")),
                "model": text_param(obj_get(run, "model")),
                "temperature": float_param(obj_get(run, "temperature")),
                "top_p": float_param(obj_get(run, "top_p")),
                "repetitions": int_param(obj_get(run, "repetitions")),
                "baseline_profile_id": text_param(obj_get(run, "baseline_profile_id")),
                "planned_fish_calls": int_param(obj_get(run, "planned_fish_calls")),
                "generated_script": bool_param(coalesce(obj_get(run, "generated_script"), False)),
                "script_brief": text_param(obj_get(run, "script_brief")),
                "generator": json_param(obj_get(run, "generator")),
                "classifier": json_param(obj_get(run, "classifier")),
                "voice_matching": json_param(obj_get(run, "voice_matching")),
            },
        )
        for line in lines:
            await self._db.query(
                _UPSERT_LINE,
                {
                    "run_id": run_id,
                    "line_index": int_param(obj_get(line, "index")),
                    "text": text_param(obj_get(line, "text")),
                    "annotated_text": text_param(obj_get(line, "annotated_text")),
                    "selected_profile_id": text_param(
                        coalesce(obj_get(line, "selected_profile_id"), obj_get(line, "profile_id"))
                    ),
                    "primary_emotion": text_param(obj_get(line, "primary_emotion")),
                    "intensity": text_param(obj_get(line, "intensity")),
                    "cues": text_array_param(obj_get(line, "cues")),
                    "reason": text_param(obj_get(line, "reason")),
                },
            )
        return {"run_id": run_id, "lines": len(lines)}

    async def upsert_call(
        self,
        run_id: str,
        repetition: int,
        letter: str,
        line_index: int,
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        call = obj_get(body, "call") or {}
        evidence = obj_get(body, "evidence") or {}
        await self._db.query(
            _UPSERT_CALL,
            {
                "run_id": run_id,
                "repetition": int_param(repetition),
                "letter": text_param(letter),
                "line_index": int_param(line_index),
                "condition": text_param(obj_get(call, "condition")),
                "profile_id": text_param(obj_get(call, "profile_id")),
                "status": text_param(obj_get(call, "status")),
                "object_key": text_param(obj_get(call, "object_key")),
                "audio_asset_id": text_param(
                    coalesce(obj_get(call, "audio_asset_id"), obj_get(evidence, "audio_asset_id"))
                ),
                "error": json_param(obj_get(call, "error")),
                "started_at": timestamp_param(obj_get(evidence, "started_at")),
                "request": json_param(obj_get(evidence, "request")),
                "bytes": int_param(obj_get(evidence, "bytes")),
                "sha256": text_param(obj_get(evidence, "sha256")),
                "content_type": text_param(obj_get(evidence, "content_type")),
                "headers_ms": float_param(obj_get(evidence, "headers_ms")),
                "first_audio_ms": float_param(obj_get(evidence, "first_audio_ms")),
                "total_ms": float_param(obj_get(evidence, "total_ms")),
                "chunk_count": int_param(obj_get(evidence, "chunk_count")),
                "probe": json_param(obj_get(evidence, "probe")),
            },
        )
        return {"saved": True}

    async def save_call_audio(
        self,
        run_id: str,
        repetition: int,
        letter: str,
        line_index: int,
        audio: bytes,
        content_type: str | None,
    ) -> dict[str, Any]:
        """Upload call audio and fill that call row's object_key, bytes, sha256 and content_type.

        The row must already exist: a missing call is 404 **before** any upload, so no orphan
        object is created.
        """

        where = {
            "run_id": run_id,
            "repetition": int_param(repetition),
            "letter": text_param(letter),
            "line_index": int_param(line_index),
        }
        if not await self._db.query(f"select 1 from run_calls where {_CALL_WHERE}", where):
            raise ApiError(404, CALL_NOT_FOUND)
        media_type = content_type_or_default(content_type)
        object_key = call_audio_key(run_id, repetition, letter, line_index, content_type)
        uploaded = await self._objects.put_bytes(object_key, audio, media_type)
        await self._db.query(
            "update run_calls set object_key=:object_key, bytes=:bytes, sha256=:sha256, "
            f"content_type=:content_type where {_CALL_WHERE}",
            {
                **where,
                "object_key": object_key,
                "bytes": uploaded["bytes"],
                "sha256": hashlib.sha256(audio).hexdigest(),
                "content_type": media_type,
            },
        )
        return {"object_key": object_key, "bytes": uploaded["bytes"]}

    async def save_output(
        self, run_id: str, name: str, audio: bytes, content_type: str | None
    ) -> dict[str, Any]:
        # Behavior change: the legacy store accepted any name. Path characters are refused, also
        # when they only appear after URL-decoding the name once more.
        if is_unsafe_object_name(name):
            raise ApiError(400, UNSAFE_OUTPUT_NAME)
        object_key = run_output_key(run_id, name)
        uploaded = await self._objects.put_bytes(
            object_key, audio, content_type_or_default(content_type)
        )
        await self._db.query(
            "insert into run_outputs (run_id,name,object_key,bytes) "
            "values (:run_id,:name,:object_key,:bytes) "
            "on conflict (run_id,name) do update set "
            "object_key=excluded.object_key,bytes=excluded.bytes",
            {"run_id": run_id, "name": name, "object_key": object_key, "bytes": uploaded["bytes"]},
        )
        return {"object_key": object_key, "bytes": uploaded["bytes"]}

    async def save_blind_mappings(
        self, run_id: str, mappings: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        for mapping in mappings:
            await self._db.query(
                "insert into run_blind_mappings (run_id,repetition,letter_a,letter_b) "
                "values (:run_id,:repetition,:letter_a,:letter_b) "
                "on conflict (run_id,repetition) do update "
                "set letter_a=excluded.letter_a,letter_b=excluded.letter_b",
                {
                    "run_id": run_id,
                    "repetition": int_param(obj_get(mapping, "repetition")),
                    "letter_a": text_param(obj_get(mapping, "A")),
                    "letter_b": text_param(obj_get(mapping, "B")),
                },
            )
        return {"saved": len(mappings)}

    async def save_speaker_scores(
        self, run_id: str, scores: Mapping[str, Any], profile_ref: str | None
    ) -> dict[str, Any]:
        for clip_id, cosine in scores.items():
            await self._db.query(
                "insert into run_speaker_scores (run_id,clip_id,cosine,profile_ref) "
                "values (:run_id,:clip_id,:cosine,:profile_ref) "
                "on conflict (run_id,clip_id) do update "
                "set cosine=excluded.cosine,profile_ref=excluded.profile_ref,scored_at=now()",
                {
                    "run_id": run_id,
                    "clip_id": clip_id,
                    "cosine": float_param(cosine),
                    "profile_ref": text_param(profile_ref),
                },
            )
        return {"saved": len(scores)}

    async def save_prosody_segments(
        self, run_id: str, segments: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        for segment in segments:
            await self._db.query(
                "insert into run_prosody_segments (run_id,clip_id,expect,contour,verdict,delta_st) "
                "values (:run_id,:clip_id,:expect,:contour,:verdict,:delta_st) "
                "on conflict (run_id,clip_id) do update set expect=excluded.expect,"
                "contour=excluded.contour,verdict=excluded.verdict,delta_st=excluded.delta_st,"
                "scored_at=now()",
                {
                    "run_id": run_id,
                    "clip_id": text_param(obj_get(segment, "id")),
                    "expect": text_param(obj_get(segment, "expect")),
                    "contour": text_param(obj_get(segment, "contour")),
                    "verdict": text_param(obj_get(segment, "verdict")),
                    "delta_st": float_param(obj_get(segment, "delta_st")),
                },
            )
        return {"saved": len(segments)}

    async def save_studio_session(self, run_id: str, summary: Mapping[str, Any]) -> dict[str, Any]:
        """Studio session summary pushed by the product API (``PUT /runs/:id/studio-session``)."""

        routing = coalesce(obj_get(summary, "routing"), {})
        now = js_now_iso()
        status = obj_get(summary, "status")
        classifier = None
        if js_truthy(obj_get(routing, "classifier_model")):
            classifier = {"model": routing["classifier_model"]}
            # JSON.stringify drops undefined properties but keeps explicit nulls.
            if "classify_strategy" in routing:
                classifier["strategy"] = routing["classify_strategy"]
            if "classifier_usage" in routing:
                classifier["usage"] = routing["classifier_usage"]
        await self.upsert_run(
            run_id,
            {
                "run": {
                    "kind": "realtime",
                    "version": coalesce(obj_get(summary, "version"), 1),
                    "started_at": coalesce(obj_get(summary, "started_at"), now),
                    "finished_at": now,
                    "status": "passed" if status == "ready" else status,
                    # The product API sends routing.voice_id (Voice UUID); voice_set is a fallback.
                    "character_id": coalesce(
                        obj_get(routing, "voice_id"), obj_get(routing, "voice_set")
                    ),
                    "model": coalesce(obj_get(summary, "model"), "unknown"),
                    "classifier": classifier,
                    # voice_matching stays empty: the product API sends no mapping trail.
                },
                "lines": coalesce(obj_get(routing, "lines"), []),
            },
        )
        for stat in coalesce(obj_get(routing, "line_stats"), []):
            await self.upsert_call(
                run_id,
                1,
                "studio",
                obj_get(stat, "index"),
                {
                    "call": {
                        "status": coalesce(obj_get(stat, "status"), "passed"),
                        "profile_id": obj_get(stat, "profile_id"),
                        "audio_asset_id": obj_get(stat, "asset_id"),
                    },
                    "evidence": {
                        "bytes": obj_get(stat, "bytes"),
                        "first_audio_ms": obj_get(stat, "first_audio_ms"),
                        "total_ms": obj_get(stat, "total_ms"),
                        "content_type": "application/octet-stream",
                    },
                },
            )
        await self._db.query(
            "update runs set metrics=:metrics,timeline=:timeline where id=:run_id",
            {
                "run_id": run_id,
                "metrics": json_param(obj_get(summary, "metrics")),
                "timeline": json_param(obj_get(summary, "timeline")),
            },
        )
        return {"run_id": run_id, "saved": True}

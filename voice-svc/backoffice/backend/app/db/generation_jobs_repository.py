"""Generation job mailbox (jobs half of ``backoffice/backend/store/pg-catalog.mjs``).

The screen enqueues jobs; the worker claims them, reports state and uploads listening assets.
Design: ``docs/DB-SCHEMA.md`` §5.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from app.api.errors import ApiError
from app.db.params import int_param, json_param, text_param
from app.db.session import Executor, Query, Row
from app.domain.js_values import js_string, js_truthy, obj_get
from app.storage.keys import (
    content_type_or_default,
    generation_job_asset_key,
    is_unsafe_object_name,
)
from app.storage.object_store import ObjectStore

JOB_NOT_FOUND = "generation job not found"
UNSAFE_ASSET_NAME = "자산 이름에 경로 문자를 쓸 수 없습니다."
RUNNER_ID_REQUIRED = "runner_id가 필요합니다."
CONFIG_SETS_INVALID = "config_sets는 문자열 배열이어야 합니다."

ANSWERED_NOTE = "사람이 답해 재개 잡 {}이 이어받았습니다."

_INSERT = """
insert into generation_jobs (id, config_set, voice_id, baseline_version_id, flags, review)
values (:id,:config_set,:voice_id,:baseline_version_id,:flags,:review)
on conflict (id) do nothing returning id
"""

# 재개 잡이 서면 그 런의 사람 대기 잡은 할 일이 끝났다 — 답은 새 잡이 들고 간다. 닫지 않으면
# 화면의 "사람 대기" 수와 Voice 삭제 가드가 이미 답한 잡을 계속 센다. needs_attention 은 접힌
# 축의 기록이라 그대로 둔다. updated_at 은 건드리지 않는다 — 런의 최신 state 를 그 순서로 고르므로
# (_LATEST_RUN_STATE) 옛 잡을 지금으로 올리면 재개가 옛 스냅샷을 복원할 수 있다.
_CLOSE_ANSWERED = """
update generation_jobs set status = 'done', note = :note,
  finished_at = coalesce(finished_at, now())
 where run_id = :run_id and status = 'awaiting_user' and id <> :id
"""

_HEARTBEAT = """
insert into generation_runners (id, last_seen_at, config_sets) values (:runner_id, now(),
  :config_sets)
on conflict (id) do update set last_seen_at = now(), config_sets = excluded.config_sets
"""

_CLAIM = """
update generation_jobs set status='running', runner_id=:runner_id, claimed_at=now(),
  updated_at=now()
 where id = (select id from generation_jobs where status='queued'{filter}
             order by created_at limit 1 for update skip locked)
 returning *
"""
_CONFIG_SET_FILTER = " and config_set = any(CAST(:config_sets AS text[]))"

# A `running` job whose runner has gone quiet: the worker died or was replaced (a new container,
# another machine). The run itself lives on in the DB snapshot and S3, so any worker can resume it.
_FAIL_STALE = """
update generation_jobs j
   set status = 'failed', note = :note, updated_at = now(), finished_at = now()
 where j.status = 'running'
   and not exists (select 1 from generation_runners r
                    where r.id = j.runner_id
                      and r.last_seen_at > now() - make_interval(secs => :stale_seconds))
 returning j.id
"""

# The newest copy of a run's state: the last job row (first run or a resume) that reported one.
_LATEST_RUN_STATE = """
select snapshot -> 'state' as state from generation_jobs
 where run_id = :run_id and snapshot -> 'state' is not null
 order by updated_at desc limit 1
"""

_SAVE_STATE = """
update generation_jobs set status = coalesce(CAST(:status AS text), status),
  run_id = coalesce(CAST(:run_id AS text), run_id),
  snapshot = coalesce(CAST(:snapshot AS jsonb), snapshot), note = :note, updated_at = now(),
  finished_at = case when CAST(:finished AS boolean) then now() else finished_at end
 where id = :id returning cancel_requested
"""

# 러너가 들고 있지 않은 상태는 취소가 여기서 끝난다. queued 는 아직 아무도 집지 않았고,
# awaiting_user·needs_attention 은 자식이 이미 끝나 finished_at 까지 찍힌 뒤라 cancel_requested
# 를 읽을 러너가 영영 없다(러너는 상태 저장 응답으로만 취소를 받는다). running 만 요청으로 남는다.
FOLDS_HERE = ("queued", "awaiting_user", "needs_attention")
_FOLDS_HERE_SQL = ", ".join(f"'{status}'" for status in FOLDS_HERE)
_CANCEL = f"""
update generation_jobs set cancel_requested = true, updated_at = now(),
  status = case when status in ({_FOLDS_HERE_SQL}) then 'cancelled' else status end,
  finished_at = case when status in ({_FOLDS_HERE_SQL}) then coalesce(finished_at, now())
                    else finished_at end
 where id = :id returning status
"""


def _uuid_param(value: Any) -> Any:
    return value if value is None or isinstance(value, str) else text_param(value)


def claim_config_sets(config_sets: Any) -> list[str] | None:
    """``None`` claims any config set; a string list restricts the claim to those sets."""

    if config_sets is None:
        return None
    if not isinstance(config_sets, list | tuple) or any(
        not isinstance(item, str) for item in config_sets
    ):
        raise ApiError(400, CONFIG_SETS_INVALID)
    return list(config_sets)


class GenerationJobsRepository:
    def __init__(self, db: Executor, objects: ObjectStore) -> None:
        self._db = db
        self._objects = objects

    async def enqueue_job(self, job_id: str, body: Mapping[str, Any] | None) -> dict[str, Any]:
        """Insert a job. ``on conflict (id) do nothing``, so a second enqueue of the same id is
        ``enqueued: False``. A queued/running job already resuming the same run is 409. A resume
        closes the run's ``awaiting_user`` jobs as ``done`` in the same transaction."""

        body = body or {}
        flags = body.get("flags")
        resume = obj_get(flags, "resume")
        if js_truthy(resume):
            resume_text = js_string(resume)
            rows = await self._db.query(
                "select id from generation_jobs where status in ('queued','running') "
                "and flags->>'resume' = :resume and id <> :id limit 1",
                {"resume": resume_text, "id": job_id},
            )
            if rows:
                raise ApiError(
                    409,
                    f"런 {resume_text}을 재개하는 잡이 이미 대기·실행 중입니다 ({rows[0]['id']}).",
                )
        insert = {
            "id": job_id,
            "config_set": text_param(body.get("config_set")),
            "voice_id": _uuid_param(body.get("voice_id")),
            "baseline_version_id": _uuid_param(body.get("baseline_version_id")),
            "flags": json_param(flags),
            "review": json_param(body.get("review")),
        }

        async def work(tx: Query) -> bool:
            rows = await tx(_INSERT, insert)
            if rows and js_truthy(resume):
                await tx(
                    _CLOSE_ANSWERED,
                    {
                        "run_id": js_string(resume),
                        "id": job_id,
                        "note": ANSWERED_NOTE.format(job_id),
                    },
                )
            return len(rows) > 0

        return {"job_id": job_id, "enqueued": await self._db.transaction(work)}

    async def list_jobs(self, *, limit: int = 50) -> dict[str, list[Row]]:
        """Jobs (snapshot without ``log_tail``, no ``review``) and runner heartbeats."""

        jobs, runners = await self._db.query_many(
            (
                "select id, status, config_set, voice_id, baseline_version_id, flags, run_id, "
                "runner_id, cancel_requested, snapshot - 'log_tail'::text as snapshot, note, "
                "created_at, claimed_at, updated_at, finished_at "
                "from generation_jobs order by created_at desc limit :limit",
                {"limit": int_param(limit)},
            ),
            ("select id, last_seen_at, config_sets from generation_runners order by id", None),
        )
        return {"jobs": jobs, "runners": runners}

    async def get_job(self, job_id: str) -> Row | None:
        rows = await self._db.query("select * from generation_jobs where id = :id", {"id": job_id})
        return rows[0] if rows else None

    async def claim_job(
        self, runner_id: str, config_sets: Sequence[str] | None = None
    ) -> Row | None:
        """Heartbeat + dequeue.

        Upserts the runner (``last_seen_at``, ``config_sets``), then locks the oldest ``queued``
        job with ``for update skip locked`` and marks it ``running``. ``None`` when nothing is
        claimable. Behavior change: with ``config_sets`` given, only jobs whose ``config_set`` is
        in that list are claimable (the legacy claim stored the list but ignored it).
        """

        if not js_truthy(runner_id):
            raise ApiError(400, RUNNER_ID_REQUIRED)
        allowed = claim_config_sets(config_sets)
        await self._db.query(
            _HEARTBEAT, {"runner_id": text_param(runner_id), "config_sets": json_param(allowed)}
        )
        params: dict[str, Any] = {"runner_id": text_param(runner_id)}
        if allowed is None:
            sql = _CLAIM.format(filter="")
        else:
            sql = _CLAIM.format(filter=_CONFIG_SET_FILTER)
            params["config_sets"] = allowed
        rows = await self._db.query(sql, params)
        return rows[0] if rows else None

    async def heartbeat(self, runner_id: str, config_sets: Sequence[str] | None = None) -> None:
        """Keep ``generation_runners.last_seen_at`` fresh while a job runs (claim only beats
        between jobs, so a long run looked like a dead runner)."""

        if not js_truthy(runner_id):
            raise ApiError(400, RUNNER_ID_REQUIRED)
        await self._db.query(
            _HEARTBEAT,
            {
                "runner_id": text_param(runner_id),
                "config_sets": json_param(claim_config_sets(config_sets)),
            },
        )

    async def fail_stale_jobs(self, stale_seconds: float, note: str) -> list[str]:
        """Close ``running`` jobs whose runner has not beaten for ``stale_seconds`` as failed.

        Resuming them is safe from any worker — the run state is in the DB snapshot and its files
        in S3 (``app.worker.sync``).
        """

        rows = await self._db.query(
            _FAIL_STALE, {"stale_seconds": float(stale_seconds), "note": text_param(note)}
        )
        return [row["id"] for row in rows]

    async def latest_run_state(self, run_id: str) -> Any:
        """The newest ``snapshot.state`` any job of this run reported, or ``None``."""

        rows = await self._db.query(_LATEST_RUN_STATE, {"run_id": text_param(run_id)})
        return rows[0]["state"] if rows else None

    async def save_job_state(self, job_id: str, body: Mapping[str, Any] | None) -> dict[str, Any]:
        """Worker state report.

        ``status``, ``run_id`` and ``snapshot`` keep the previous value when null; ``note`` is
        always overwritten; a truthy ``finished`` stamps ``finished_at``. Returns the job's
        current ``cancel_requested``. Behavior change: an unknown job id is 404 (was a silent 200).
        """

        body = body or {}
        rows = await self._db.query(
            _SAVE_STATE,
            {
                "id": job_id,
                "status": text_param(body.get("status")),
                "run_id": text_param(body.get("run_id")),
                "snapshot": json_param(body.get("snapshot")),
                "note": text_param(body.get("note")),
                "finished": js_truthy(body.get("finished", False)),
            },
        )
        if not rows:
            raise ApiError(404, JOB_NOT_FOUND)
        return {"cancel_requested": rows[0]["cancel_requested"]}

    async def save_job_asset(
        self, job_id: str, name: str, audio: bytes, content_type: str | None
    ) -> dict[str, Any]:
        """Upload a listening asset under ``generation-jobs/<job-id>/<name>``. No DB row.

        Path characters in the name are 400 (also after one more URL-decoding pass), a missing
        job is 404 — both before any upload.
        """

        if is_unsafe_object_name(name):
            raise ApiError(400, UNSAFE_ASSET_NAME)
        if not await self._db.query(
            "select id from generation_jobs where id = :id", {"id": job_id}
        ):
            raise ApiError(404, JOB_NOT_FOUND)
        object_key = generation_job_asset_key(job_id, name)
        uploaded = await self._objects.put_bytes(
            object_key, audio, content_type_or_default(content_type)
        )
        return {"object_key": object_key, "bytes": uploaded["bytes"]}

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Set ``cancel_requested``. A job in ``FOLDS_HERE`` (queued, awaiting_user,
        needs_attention — no runner holds it) becomes ``cancelled`` at once, keeping the
        ``finished_at`` the runner already stamped; ``running`` only keeps the request for
        the worker, and finished statuses stay as they are."""

        rows = await self._db.query(_CANCEL, {"id": job_id})
        return {"cancelled": len(rows) > 0, "status": rows[0]["status"] if rows else None}

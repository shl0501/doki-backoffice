"""Voice production ledger (port of ``backoffice/backend/store/pg-voices.mjs``).

Expected failures raise ``ApiError`` (400·404·409·502). Publishing has two phases
(``services/voice_publisher``): :meth:`begin_publication` writes a pending row, the caller sends it
outside any transaction, then :meth:`complete_publication` / :meth:`fail_publication` /
:meth:`retryable_publication` close it. :meth:`with_publication_lock` scopes publish, retry and
retire to one pinned connection holding a per-voice session advisory lock.
Schema: ``app/db/schema/voice-ledger.sql``; design: ``docs/DB-SCHEMA.md`` §6.
"""

import uuid as uuidlib
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from app.api.errors import ApiError
from app.db.params import int_param, json_param, text_param
from app.db.session import Executor, LockResult, PinnedSession, Query, Row, sqlstate
from app.db.voice_ledger_rules import (
    EMOTION_NAME,
    REMOTE_PUBLICATION_STATUSES,
    REVIEW_STATUSES,
    build_payload,
    is_uuid_text,
    provider_labels,
    required_text,
    string_array,
    uuid_value,
    voice_labels,
)
from app.domain.js_values import (
    coalesce,
    is_js_integer,
    is_js_object,
    js_slice,
    js_string,
    js_truthy,
    normalized_json,
    obj_get,
    strict_deep_equal,
)
from app.domain.voice.emotion_defaults import default_emotion_definition
from app.domain.voice.languages import voice_language

UNIQUE_VIOLATION = "23505"
LOCK_BUSY = "another publication operation is in progress for this voice"
NOT_PENDING = "publication is not pending"
PENDING_BLOCKS_RETIREMENT = "pending publication must be retried before retirement"
NEVER_PUBLISHED = "voice has never been published"
PENDING_BLOCKS_DELETION = "pending publication must be retried before deletion"
ACTIVE_BLOCKS_DELETION = "voice must be retired before deletion"
OPEN_JOB_BLOCKS_DELETION = "a generation job for this voice is still open"
# The base-only candidate's emotion: the product speaks every line with this profile (jev picks
# `neutral`, else the first profile) and carries the emotion in drama directives.
BASE_CANDIDATE_EMOTION = "neutral"
# generation_jobs.status values a job cannot come back from (generation-jobs.sql).
FINISHED_JOB_STATUSES = ("done", "failed", "cancelled")
MAX_ERROR_LENGTH = 2000


class AdvisoryLocks(Protocol):
    async def with_session_advisory_lock[T](
        self, lock_key: str, work: Callable[[PinnedSession], Awaitable[T]]
    ) -> LockResult[T]: ...


async def _lock_voice(tx: Query, voice_id: str) -> Row:
    rows = await tx("select * from voices where id=:voice_id for update", {"voice_id": voice_id})
    if not rows:
        raise ApiError(404, "voice not found")
    return rows[0]


# A row only the runner ever wrote: name-only, no classifier evidence. Such a row is filled with
# the language defaults; anything a person edited (any evidence at all) is left alone.
_PLACEHOLDER = (
    "voice_emotions.labels = '{}' and voice_emotions.best_for = '{}' "
    "and voice_emotions.avoid_for = '{}' and voice_emotions.default_cues = '{}'"
)


async def _ensure_emotion_definition(tx: Query, voice_id: str, emotion: str, language: Any) -> None:
    """Create the definition row for ``emotion`` if missing — from the per-language defaults
    when the emotion is one of the lab's six, from the name alone otherwise — and fill a
    name-only placeholder the same way. A definition with any evidence is never overwritten."""

    default = default_emotion_definition(language, emotion)
    if default is None:
        await tx(
            "insert into voice_emotions (voice_id,emotion,display_name,voice_description) "
            "values (:voice_id,:emotion,:emotion,:emotion) on conflict (voice_id,emotion) "
            "do nothing",
            {"voice_id": voice_id, "emotion": emotion},
        )
        return
    await tx(
        "insert into voice_emotions "
        "(voice_id,emotion,display_name,voice_description,labels,best_for,avoid_for,default_cues) "
        "values (:voice_id,:emotion,:display_name,:voice_description,:labels,:best_for,"
        ":avoid_for,:default_cues) "
        "on conflict (voice_id,emotion) do update set "
        "display_name=excluded.display_name,voice_description=excluded.voice_description,"
        "labels=excluded.labels,best_for=excluded.best_for,avoid_for=excluded.avoid_for,"
        "default_cues=excluded.default_cues,updated_at=now() "
        f"where {_PLACEHOLDER}",
        {"voice_id": voice_id, "emotion": emotion, **default},
    )


def _error_text(value: Any) -> str:
    """``String(error ?? "").slice(0, 2000)``."""

    return js_slice(js_string(coalesce(value, "")), MAX_ERROR_LENGTH)


class VoiceLedgerRepository:
    def __init__(self, db: Executor, locks: AdvisoryLocks | None = None) -> None:
        self._db = db
        self._locks = locks

    async def with_publication_lock[T](
        self, raw_voice_id: Any, work: Callable[["VoiceLedgerRepository"], Awaitable[T]]
    ) -> T:
        """Run ``work`` with a ledger bound to one pinned connection holding the voice's lock.

        Contention is 409 immediately (no waiting).
        """

        voice_id = uuid_value(raw_voice_id, "voice_id")
        if self._locks is None:
            raise RuntimeError("publication locks need a Database")
        locks = self._locks
        result = await locks.with_session_advisory_lock(
            f"voice-publication:{voice_id}",
            lambda session: work(VoiceLedgerRepository(session, locks)),
        )
        if not result.locked:
            raise ApiError(409, LOCK_BUSY)
        return result.value  # type: ignore[return-value]

    # ── voices, baselines, emotions ───────────────────────────────────────────

    async def create_voice(self, body: Mapping[str, Any] | None) -> dict[str, Row]:
        body = body or {}
        voice_name = required_text(body.get("name"), "name", 64)
        baseline = body.get("baseline")
        if not is_js_object(baseline):
            raise ApiError(400, "baseline is required")
        reference_id = required_text(
            obj_get(baseline, "provider_reference_id"), "baseline.provider_reference_id", 128
        )
        # 한 Voice 는 언어 하나 — 생성 때 정하고 바꾸지 않는다. 없으면 ko(화면 ③ 전 생성 폼 호환).
        language = voice_language(body.get("language"))
        labels = voice_labels(body)
        baseline_labels = provider_labels(baseline, "baseline.")
        voice_id = str(uuidlib.uuid4())
        created_by = text_param(body.get("created_by"))

        async def work(tx: Query) -> dict[str, Row]:
            voices = await tx(
                "insert into voices (id,name,language,display_name,description,"
                "publication_status,provenance,created_by) "
                "values (:id,:name,:language,:display_name,:description,'created',:provenance,"
                ":created_by) returning *",
                {
                    "id": voice_id,
                    "name": voice_name,
                    "language": language,
                    **labels,
                    "provenance": json_param(body.get("provenance")),
                    "created_by": created_by,
                },
            )
            baselines = await tx(
                "insert into voice_baselines "
                "(voice_id,version,provider,provider_reference_id,title,provider_title,"
                "provider_description,provenance,registered_by) "
                "values (:voice_id,1,:provider,:provider_reference_id,:title,:provider_title,"
                ":provider_description,:provenance,:registered_by) returning *",
                {
                    "voice_id": voice_id,
                    "provider": text_param(coalesce(obj_get(baseline, "provider"), "fish")),
                    "provider_reference_id": reference_id,
                    "title": text_param(obj_get(baseline, "title")),
                    **baseline_labels,
                    "provenance": json_param(coalesce(obj_get(baseline, "provenance"), {})),
                    "registered_by": created_by,
                },
            )
            return {"voice": voices[0], "baseline": baselines[0]}

        try:
            return await self._db.transaction(work)
        except ApiError:
            raise
        except Exception as error:
            if sqlstate(error) == UNIQUE_VIOLATION:
                raise ApiError(409, f"voice name already exists: {voice_name}") from None
            raise

    async def list_voices(self) -> list[Row]:
        return await self._db.query(
            """select v.id, v.name, v.display_name, v.language, v.publication_status,
                      v.published_version,
                      v.published_voice_version_id, v.published_at, v.created_at, v.updated_at,
                      (select count(*)::int from voice_baselines b where b.voice_id=v.id)
                        baseline_count,
                      (select count(*)::int from voice_emotion_models m where m.voice_id=v.id)
                        model_count,
                      (select d.revision from voice_drafts d where d.voice_id=v.id and
                        d.status='open') draft_revision,
                      (select p.id from voice_publications p where p.voice_id=v.id and
                        p.status='pending') pending_publication_id
                 from voices v order by v.created_at desc"""
        )

    async def get_voice(self, raw_voice_id: Any) -> dict[str, Any] | None:
        voice_id = uuid_value(raw_voice_id, "voice_id")
        p = {"voice_id": voice_id}
        (
            voice,
            baselines,
            emotions,
            models,
            drafts,
            draft_emotions,
            publications,
        ) = await self._db.query_many(
            ("select * from voices where id=:voice_id", p),
            ("select * from voice_baselines where voice_id=:voice_id order by version desc", p),
            ("select * from voice_emotions where voice_id=:voice_id order by emotion", p),
            (
                """select m.*, e.emotion, b.version as baseline_version
                         from voice_emotion_models m
                         join voice_emotions e on e.id=m.voice_emotion_id
                         join voice_baselines b on b.id=m.baseline_id
                        where m.voice_id=:voice_id order by e.emotion, m.version desc""",
                p,
            ),
            ("select * from voice_drafts where voice_id=:voice_id and status='open'", p),
            (
                """select de.draft_id, de.voice_emotion_id, e.emotion, de.emotion_model_id
                         from voice_draft_emotions de join voice_emotions e on
                           e.id=de.voice_emotion_id
                        where de.voice_id=:voice_id order by e.emotion""",
                p,
            ),
            (
                """select id, status, version, voice_version_id, baseline_id, draft_id, attempts,
                              last_error, published_by, requested_at, published_at, retired_at,
                                payload
                         from voice_publications where voice_id=:voice_id order by requested_at
                           desc""",
                p,
            ),
        )
        if not voice:
            return None
        draft = None
        if drafts:
            open_draft = drafts[0]
            draft = {
                **open_draft,
                "emotions": [
                    {key: value for key, value in row.items() if key != "draft_id"}
                    for row in draft_emotions
                    if row["draft_id"] == open_draft["id"]
                ],
            }
        latest = next((row for row in publications if row["status"] == "published"), None)
        published = None
        if latest is not None:
            entries = coalesce(obj_get(latest.get("payload"), "emotions"), [])
            published = {
                "publication_id": latest["id"],
                "version": latest["version"],
                "voice_version_id": latest["voice_version_id"],
                "published_at": latest["published_at"],
                "baseline_id": latest["baseline_id"],
                "emotions": [
                    {
                        "emotion": obj_get(entry, "emotion"),
                        "emotion_model_id": obj_get(obj_get(entry, "model"), "id"),
                        "provider_reference_id": obj_get(
                            obj_get(entry, "model"), "provider_reference_id"
                        ),
                    }
                    for entry in entries
                ],
            }
        return {
            **voice[0],
            "baselines": baselines,
            "emotions": emotions,
            "emotion_models": models,
            "draft": draft,
            "published": published,
            "publications": [
                {key: value for key, value in row.items() if key != "payload"}
                for row in publications
            ],
        }

    async def get_baseline(self, raw_voice_id: Any, raw_baseline_id: Any) -> Row | None:
        if not is_uuid_text(raw_voice_id) or not is_uuid_text(raw_baseline_id):
            return None
        rows = await self._db.query(
            "select b.*, v.name as voice_name from voice_baselines b join voices v on "
            "v.id=b.voice_id "
            "where b.voice_id=:voice_id and b.id=:baseline_id",
            {"voice_id": js_string(raw_voice_id), "baseline_id": js_string(raw_baseline_id)},
        )
        return rows[0] if rows else None

    async def add_baseline(self, raw_voice_id: Any, body: Mapping[str, Any] | None) -> Row:
        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        reference_id = required_text(
            body.get("provider_reference_id"), "provider_reference_id", 128
        )
        labels = provider_labels(body)

        async def work(tx: Query) -> Row:
            await _lock_voice(tx, voice_id)
            rows = await tx(
                "insert into voice_baselines "
                "(voice_id,version,provider,provider_reference_id,title,provider_title,"
                "provider_description,provenance,registered_by) "
                "select "
                ":voice_id,coalesce(max(version),0)+1,:provider,:provider_reference_id,:title,"
                ":provider_title,:provider_description,:provenance,:registered_by "
                "from voice_baselines where voice_id=:voice_id "
                "returning *",
                {
                    "voice_id": voice_id,
                    # Missing provider → fish; an explicit null is kept (legacy default param).
                    "provider": text_param(body.get("provider", "fish")),
                    "provider_reference_id": reference_id,
                    "title": text_param(body.get("title")),
                    **labels,
                    "provenance": json_param(coalesce(body.get("provenance"), {})),
                    "registered_by": text_param(body.get("registered_by")),
                },
            )
            return rows[0]

        return await self._db.transaction(work)

    async def update_voice_labels(self, raw_voice_id: Any, body: Mapping[str, Any] | None) -> Row:
        """Service name and description (both replaced; blank or null clears). 404 if no voice."""

        voice_id = uuid_value(raw_voice_id, "voice_id")
        labels = voice_labels(body or {})
        rows = await self._db.query(
            "update voices set display_name=:display_name, description=:description, "
            "updated_at=now() where id=:voice_id returning *",
            {"voice_id": voice_id, **labels},
        )
        if not rows:
            raise ApiError(404, "voice not found")
        return rows[0]

    async def set_baseline_provider_labels(
        self, raw_voice_id: Any, raw_baseline_id: Any, labels: Mapping[str, Any]
    ) -> Row:
        """The Fish model's name and description as read from Fish (both replaced)."""

        voice_id = uuid_value(raw_voice_id, "voice_id")
        baseline_id = uuid_value(raw_baseline_id, "baseline_id")
        rows = await self._db.query(
            "update voice_baselines set provider_title=:provider_title, "
            "provider_description=:provider_description "
            "where id=:baseline_id and voice_id=:voice_id returning *",
            {"voice_id": voice_id, "baseline_id": baseline_id, **provider_labels(labels)},
        )
        if not rows:
            raise ApiError(404, "baseline not found")
        return rows[0]

    async def upsert_emotion(
        self, raw_voice_id: Any, raw_emotion: Any, body: Mapping[str, Any] | None
    ) -> Row:
        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        emotion = required_text(raw_emotion, "emotion", 64)
        if EMOTION_NAME.fullmatch(emotion) is None:
            raise ApiError(400, "emotion must match [a-z0-9][a-z0-9_-]*")
        if not await self._db.query(
            "select 1 from voices where id=:voice_id", {"voice_id": voice_id}
        ):
            raise ApiError(404, "voice not found")
        params = {
            "voice_id": voice_id,
            "emotion": emotion,
            "display_name": required_text(
                coalesce(body.get("display_name"), emotion), "display_name", 128
            ),
            "voice_description": required_text(
                coalesce(body.get("voice_description"), emotion), "voice_description", 1000
            ),
            "labels": string_array(body.get("labels"), "labels"),
            "best_for": string_array(body.get("best_for"), "best_for"),
            "avoid_for": string_array(body.get("avoid_for"), "avoid_for"),
            "default_cues": string_array(body.get("default_cues"), "default_cues"),
            "prosody": json_param(body.get("prosody")),
        }
        rows = await self._db.query(
            """insert into voice_emotions
                 (voice_id,emotion,display_name,voice_description,labels,best_for,avoid_for,default_cues,prosody)
               values
                 (:voice_id,:emotion,:display_name,:voice_description,:labels,:best_for,:avoid_for,
                       :default_cues,:prosody)
               on conflict (voice_id,emotion) do update set
                 display_name=excluded.display_name,voice_description=excluded.voice_description,
                 labels=excluded.labels,best_for=excluded.best_for,avoid_for=excluded.avoid_for,
                 default_cues=excluded.default_cues,prosody=excluded.prosody,updated_at=now()
               returning *""",
            params,
        )
        return rows[0]

    # ── candidates and review ────────────────────────────────────────────────

    async def register_candidates(
        self, raw_voice_id: Any, body: Mapping[str, Any] | None
    ) -> list[Row]:
        """Worker candidate registration, idempotent on (generation_job_id, emotion,
        candidate_index).

        A replay with the same key must match the stored content exactly (else 409); a changed
        candidate needs a new index. A missing emotion definition is created from the per-language
        defaults (``emotion_defaults``, the Voice's language); a name-only placeholder left by an
        older registration is filled the same way, while a definition someone already edited is
        never touched. The whole batch is one transaction.
        """

        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        baseline_id = uuid_value(body.get("baseline_id"), "baseline_id")
        job_id = required_text(body.get("generation_job_id"), "generation_job_id")
        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ApiError(400, "candidates is required")
        normalized = []
        for index, candidate in enumerate(candidates):
            field = f"candidates[{index}]"
            candidate_index = obj_get(candidate, "candidate_index")
            if not is_js_integer(candidate_index) or candidate_index < 0:
                raise ApiError(400, f"{field}.candidate_index must be a non-negative integer")
            title = obj_get(candidate, "title")
            normalized.append(
                {
                    "emotion": required_text(obj_get(candidate, "emotion"), f"{field}.emotion", 64),
                    "candidate_index": int(candidate_index),
                    "provider": js_string(coalesce(obj_get(candidate, "provider"), "fish")),
                    "provider_reference_id": required_text(
                        obj_get(candidate, "provider_reference_id"),
                        f"{field}.provider_reference_id",
                        128,
                    ),
                    "title": None if title is None else js_string(title),
                    "gate": normalized_json(obj_get(candidate, "gate")),
                    "stress": normalized_json(obj_get(candidate, "stress")),
                    "acceptance": normalized_json(obj_get(candidate, "acceptance")),
                    "provenance": normalized_json(coalesce(obj_get(candidate, "provenance"), {})),
                }
            )

        async def work(tx: Query) -> list[Row]:
            voice = await _lock_voice(tx, voice_id)
            if not await tx(
                "select id from voice_baselines where id=:baseline_id and voice_id=:voice_id",
                {"baseline_id": baseline_id, "voice_id": voice_id},
            ):
                raise ApiError(400, "baseline_id does not belong to voice_id")
            saved: list[Row] = []
            for candidate in normalized:
                await _ensure_emotion_definition(
                    tx, voice_id, candidate["emotion"], voice.get("language")
                )
                emotions = await tx(
                    "select id from voice_emotions where voice_id=:voice_id and emotion=:emotion",
                    {"voice_id": voice_id, "emotion": candidate["emotion"]},
                )
                emotion_id = emotions[0]["id"]
                replay = await tx(
                    "select * from voice_emotion_models where generation_job_id=:job_id "
                    "and voice_emotion_id=:emotion_id and candidate_index=:candidate_index",
                    {
                        "job_id": job_id,
                        "emotion_id": emotion_id,
                        "candidate_index": candidate["candidate_index"],
                    },
                )
                if replay:
                    existing = replay[0]
                    scalar_matches = (
                        existing["baseline_id"] == baseline_id
                        and existing["provider"] == candidate["provider"]
                        and existing["provider_reference_id"] == candidate["provider_reference_id"]
                        and existing["title"] == candidate["title"]
                    )
                    evidence_matches = all(
                        strict_deep_equal(existing[key], candidate[key])
                        for key in ("gate", "stress", "acceptance", "provenance")
                    )
                    if not scalar_matches or not evidence_matches:
                        raise ApiError(
                            409, "candidate replay conflicts with immutable registered content"
                        )
                    saved.append({**existing, "emotion": candidate["emotion"]})
                    continue
                rows = await tx(
                    """insert into voice_emotion_models
                         (voice_id,voice_emotion_id,baseline_id,version,generation_job_id,candidate_index,
                          provider,provider_reference_id,title,gate,stress,acceptance,provenance)
                       select :voice_id,:emotion_id,:baseline_id,coalesce(max(version),0)+1,:job_id,
                              :candidate_index,:provider,:provider_reference_id,:title,:gate,:stress,
                              :acceptance,:provenance
                         from voice_emotion_models where voice_emotion_id=:emotion_id
                       returning *""",
                    {
                        "voice_id": voice_id,
                        "emotion_id": emotion_id,
                        "baseline_id": baseline_id,
                        "job_id": job_id,
                        "candidate_index": candidate["candidate_index"],
                        "provider": candidate["provider"],
                        "provider_reference_id": candidate["provider_reference_id"],
                        "title": candidate["title"],
                        "gate": json_param(candidate["gate"]),
                        "stress": json_param(candidate["stress"]),
                        "acceptance": json_param(candidate["acceptance"]),
                        "provenance": json_param(candidate["provenance"]),
                    },
                )
                saved.append({**rows[0], "emotion": candidate["emotion"]})
            return saved

        return await self._db.transaction(work)

    async def ensure_base_candidate(
        self, raw_voice_id: Any, raw_baseline_id: Any, body: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """The baseline itself as the Voice's one publish candidate (``BASE_CANDIDATE_EMOTION``).

        No generation job: the row points at the baseline's own Fish reference and is approved on
        creation — the baseline is what was listened to. The emotion definition is created from
        the per-language defaults like a job's candidate. Idempotent per baseline: an existing
        jobless row with the same reference comes back with ``created: False``.
        """

        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        baseline_id = uuid_value(raw_baseline_id, "baseline_id")
        reviewed_by = text_param(body.get("reviewed_by"))
        emotion = BASE_CANDIDATE_EMOTION

        async def work(tx: Query) -> dict[str, Any]:
            voice = await _lock_voice(tx, voice_id)
            baselines = await tx(
                "select * from voice_baselines where id=:baseline_id and voice_id=:voice_id",
                {"baseline_id": baseline_id, "voice_id": voice_id},
            )
            if not baselines:
                raise ApiError(404, "baseline not found")
            baseline = baselines[0]
            await _ensure_emotion_definition(tx, voice_id, emotion, voice.get("language"))
            emotions = await tx(
                "select id from voice_emotions where voice_id=:voice_id and emotion=:emotion",
                {"voice_id": voice_id, "emotion": emotion},
            )
            emotion_id = emotions[0]["id"]
            existing = await tx(
                "select * from voice_emotion_models where voice_emotion_id=:emotion_id "
                "and baseline_id=:baseline_id and generation_job_id is null "
                "and provider_reference_id=:provider_reference_id order by version limit 1",
                {
                    "emotion_id": emotion_id,
                    "baseline_id": baseline_id,
                    "provider_reference_id": baseline["provider_reference_id"],
                },
            )
            if existing:
                return {**existing[0], "emotion": emotion, "created": False}
            rows = await tx(
                """insert into voice_emotion_models
                     (voice_id,voice_emotion_id,baseline_id,version,provider,provider_reference_id,
                      title,review_status,reviewed_by,reviewed_at,provenance)
                   select :voice_id,:emotion_id,:baseline_id,coalesce(max(version),0)+1,:provider,
                          :provider_reference_id,:title,'approved',:reviewed_by,now(),:provenance
                     from voice_emotion_models where voice_emotion_id=:emotion_id
                   returning *""",
                {
                    "voice_id": voice_id,
                    "emotion_id": emotion_id,
                    "baseline_id": baseline_id,
                    "provider": baseline["provider"],
                    "provider_reference_id": baseline["provider_reference_id"],
                    "title": baseline.get("title"),
                    "reviewed_by": reviewed_by,
                    "provenance": json_param(
                        {"source": "base_only", "baseline_version": baseline.get("version")}
                    ),
                },
            )
            return {**rows[0], "emotion": emotion, "created": True}

        return await self._db.transaction(work)

    async def review_model(self, raw_model_id: Any, body: Mapping[str, Any] | None) -> Row | None:
        body = body or {}
        model_id = uuid_value(raw_model_id, "emotion_model_id")
        review_status = body.get("review_status")
        if not isinstance(review_status, str) or review_status not in REVIEW_STATUSES:
            raise ApiError(400, "review_status must be pending, approved, or rejected")
        rejection_reason = body.get("rejection_reason")
        if review_status == "rejected" and not js_truthy(rejection_reason):
            raise ApiError(400, "rejection_reason is required when rejected")
        rows = await self._db.query(
            "update voice_emotion_models set review_status=:review_status,reviewed_by=:reviewed_by,"
            "reviewed_at=now(),rejection_reason=:rejection_reason where id=:model_id returning *",
            {
                "model_id": model_id,
                "review_status": review_status,
                "reviewed_by": text_param(body.get("reviewed_by")),
                "rejection_reason": text_param(rejection_reason),
            },
        )
        return rows[0] if rows else None

    async def update_model(self, raw_model_id: Any, body: Mapping[str, Any] | None) -> Row | None:
        """Pruning and evidence writes. ``active: false`` stamps ``retired_at`` (once) and appends
        the reason to ``notes`` with ``concat_ws(' | ', notes, reason)``; ``active: true`` clears
        ``retired_at``. An explicit ``notes`` replaces the notes instead."""

        body = body or {}
        model_id = uuid_value(raw_model_id, "emotion_model_id")
        # `active !== undefined && typeof active !== "boolean"`: an explicit null is rejected too.
        if "active" in body and not isinstance(body["active"], bool):
            raise ApiError(400, "active must be a boolean")
        rows = await self._db.query(
            """update voice_emotion_models set
                 active = coalesce(CAST(:active AS boolean), active),
                 retired_at = case when CAST(:active AS boolean) is false then coalesce(retired_at,
                   now())
                                   when CAST(:active AS boolean) is true then null else retired_at
                                     end,
                 notes = case when CAST(:notes AS text) is not null then CAST(:notes AS text)
                              when CAST(:active AS boolean) is false and CAST(:reason AS text) is
                                not null
                                then concat_ws(' | ', notes, CAST(:reason AS text))
                              else notes end,
                 gate = coalesce(CAST(:gate AS jsonb), gate), stress = coalesce(CAST(:stress AS
                   jsonb), stress),
                 battery = coalesce(CAST(:battery AS jsonb), battery),
                 acceptance = coalesce(CAST(:acceptance AS jsonb), acceptance)
               where id=:model_id returning *""",
            {
                "model_id": model_id,
                "active": body.get("active"),
                "notes": text_param(body.get("notes")),
                "reason": text_param(body.get("reason")),
                "gate": json_param(body.get("gate")),
                "stress": json_param(body.get("stress")),
                "battery": json_param(body.get("battery")),
                "acceptance": json_param(body.get("acceptance")),
            },
        )
        return rows[0] if rows else None

    # ── draft ────────────────────────────────────────────────────────────────

    async def save_draft(self, raw_voice_id: Any, body: Mapping[str, Any] | None) -> dict[str, Any]:
        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        baseline_id = uuid_value(body.get("baseline_id"), "baseline_id")
        model_ids = body.get("emotion_model_ids")
        if not isinstance(model_ids, list):
            raise ApiError(400, "emotion_model_ids must be an array")
        emotion_model_ids = [uuid_value(item, "emotion_model_ids") for item in model_ids]
        expected_revision = body.get("expected_revision")
        actor = text_param(body.get("actor"))

        async def work(tx: Query) -> dict[str, Any]:
            await _lock_voice(tx, voice_id)
            if await tx(
                "select id from voice_publications where voice_id=:voice_id and status='pending'",
                {"voice_id": voice_id},
            ):
                raise ApiError(409, "draft cannot change while a publication is pending")
            if not await tx(
                "select id from voice_baselines where id=:baseline_id and voice_id=:voice_id "
                "and status<>'retired'",
                {"baseline_id": baseline_id, "voice_id": voice_id},
            ):
                raise ApiError(400, "baseline_id does not belong to voice_id")
            existing = await tx(
                "select * from voice_drafts where voice_id=:voice_id and status='open' for update",
                {"voice_id": voice_id},
            )
            current_revision = existing[0]["revision"] if existing else None
            if expected_revision is not None and not strict_deep_equal(
                current_revision, expected_revision
            ):
                raise ApiError(409, "draft revision conflict")
            if existing:
                # Draft emotion rows reference (voice_id, baseline_id, draft_id); clear them before
                # the baseline can change.
                await tx(
                    "delete from voice_draft_emotions where draft_id=:draft_id",
                    {"draft_id": existing[0]["id"]},
                )
                rows = await tx(
                    "update voice_drafts set baseline_id=:baseline_id,revision=revision+1,"
                    "updated_at=now() where id=:draft_id returning *",
                    {"draft_id": existing[0]["id"], "baseline_id": baseline_id},
                )
            else:
                rows = await tx(
                    "insert into voice_drafts (voice_id,baseline_id,created_by) "
                    "values (:voice_id,:baseline_id,:actor) returning *",
                    {"voice_id": voice_id, "baseline_id": baseline_id, "actor": actor},
                )
            draft = rows[0]
            seen: set[str] = set()
            for model_id in emotion_model_ids:
                models = await tx(
                    "select id,voice_emotion_id from voice_emotion_models "
                    "where id=:model_id and voice_id=:voice_id and baseline_id=:baseline_id",
                    {"model_id": model_id, "voice_id": voice_id, "baseline_id": baseline_id},
                )
                if not models:
                    raise ApiError(
                        400, f"emotion model cannot be mixed into this baseline: {model_id}"
                    )
                emotion_id = models[0]["voice_emotion_id"]
                if emotion_id in seen:
                    raise ApiError(400, "one model per emotion in a draft")
                seen.add(emotion_id)
                await tx(
                    "insert into voice_draft_emotions "
                    "(voice_id,baseline_id,draft_id,voice_emotion_id,emotion_model_id) "
                    "values (:voice_id,:baseline_id,:draft_id,:emotion_id,:model_id)",
                    {
                        "voice_id": voice_id,
                        "baseline_id": baseline_id,
                        "draft_id": draft["id"],
                        "emotion_id": emotion_id,
                        "model_id": model_id,
                    },
                )
            return {**draft, "emotion_model_ids": emotion_model_ids}

        return await self._db.transaction(work)

    # ── publication ──────────────────────────────────────────────────────────

    async def begin_publication(
        self, raw_voice_id: Any, body: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """Phase 1: validate locally and insert the pending row. The remote call happens outside."""

        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        expected_revision = body.get("expected_revision")
        published_by = body.get("published_by")

        async def work(tx: Query) -> dict[str, Any]:
            voice = await _lock_voice(tx, voice_id)
            drafts = await tx(
                "select * from voice_drafts where voice_id=:voice_id and status='open' for update",
                {"voice_id": voice_id},
            )
            if not drafts:
                raise ApiError(400, "draft does not exist")
            draft = drafts[0]
            if expected_revision is not None and not strict_deep_equal(
                draft["revision"], expected_revision
            ):
                raise ApiError(409, "draft revision conflict")
            if await tx(
                "select id from voice_publications where voice_id=:voice_id and status='pending'",
                {"voice_id": voice_id},
            ):
                raise ApiError(409, "a publication is already pending — retry it or wait")
            if await tx(
                """select m.id from voice_draft_emotions de
                     join voice_emotion_models m on m.id=de.emotion_model_id
                    where de.draft_id=:draft_id and
                      (m.review_status<>'approved' or not m.active or m.retired_at is not null
                       or m.baseline_id<>:baseline_id)""",
                {"draft_id": draft["id"], "baseline_id": draft["baseline_id"]},
            ):
                raise ApiError(
                    400, "draft contains an unapproved, inactive, or mixed-baseline model"
                )
            emotions = await tx(
                """select e.emotion, e.display_name, e.voice_description, e.labels, e.best_for,
                          e.avoid_for, e.default_cues, e.prosody,
                          m.id as model_id, m.version as model_version, m.provider as
                            model_provider,
                          m.provider_reference_id as model_reference_id
                     from voice_draft_emotions de
                     join voice_emotions e on e.id=de.voice_emotion_id
                     join voice_emotion_models m on m.id=de.emotion_model_id
                    where de.draft_id=:draft_id order by e.emotion""",
                {"draft_id": draft["id"]},
            )
            if not emotions:
                raise ApiError(400, "publish requires at least one approved emotion model")
            baselines = await tx(
                "select * from voice_baselines where id=:baseline_id",
                {"baseline_id": draft["baseline_id"]},
            )
            publication_id = str(uuidlib.uuid4())
            payload = build_payload(
                voice=voice,
                baseline=baselines[0],
                emotions=emotions,
                publication_id=publication_id,
                draft=draft,
                published_by=published_by,
            )
            rows = await tx(
                "insert into voice_publications "
                "(id,voice_id,draft_id,baseline_id,status,payload,published_by) "
                "values (:id,:voice_id,:draft_id,:baseline_id,'pending',:payload,:published_by) "
                "returning *",
                {
                    "id": publication_id,
                    "voice_id": voice_id,
                    "draft_id": draft["id"],
                    "baseline_id": draft["baseline_id"],
                    "payload": json_param(payload),
                    "published_by": text_param(published_by),
                },
            )
            return {"publication": rows[0], "payload": payload}

        return await self._db.transaction(work)

    async def get_publication(self, raw_voice_id: Any, raw_publication_id: Any) -> Row | None:
        rows = await self._db.query(
            "select * from voice_publications where voice_id=:voice_id and id=:publication_id",
            {
                "voice_id": uuid_value(raw_voice_id, "voice_id"),
                "publication_id": uuid_value(raw_publication_id, "publication_id"),
            },
        )
        return rows[0] if rows else None

    async def complete_publication(self, publication_id: str, response: Any) -> dict[str, Row]:
        """Phase 3 (success): record the returned version, mirror it on the voice, close the
        draft."""

        status = obj_get(response, "publication_status")
        if not isinstance(status, str) or status not in REMOTE_PUBLICATION_STATUSES:
            raise ApiError(502, "product API returned an unknown publication status")
        remotely_inactive = status == "inactive"
        version = int_param(obj_get(response, "version"))
        voice_version_id = obj_get(response, "voice_version_id")

        async def work(tx: Query) -> dict[str, Row]:
            rows = await tx(
                """update voice_publications set status=:status, version=:version,
                     voice_version_id=:voice_version_id, response=:response, published_at=now(),
                     retired_at=case when CAST(:status AS text)='retired' then now() else null end,
                     last_error=null
                   where id=:publication_id and status='pending' returning *""",
                {
                    "publication_id": publication_id,
                    "status": "retired" if remotely_inactive else "published",
                    "version": version,
                    "voice_version_id": voice_version_id,
                    "response": json_param(response),
                },
            )
            if not rows:
                raise ApiError(409, NOT_PENDING)
            publication = rows[0]
            if remotely_inactive:
                await tx(
                    "update voice_publications set status='retired', "
                    "retired_at=coalesce(retired_at,now()) where voice_id=:voice_id and "
                    "status='published'",
                    {"voice_id": publication["voice_id"]},
                )
            voices = await tx(
                "update voices set published_version=:version, "
                "published_voice_version_id=:voice_version_id, "
                "publication_status=:publication_status, "
                "published_at=now(), updated_at=now() where id=:voice_id returning *",
                {
                    "voice_id": publication["voice_id"],
                    "version": version,
                    "voice_version_id": voice_version_id,
                    "publication_status": "inactive" if remotely_inactive else "active",
                },
            )
            if publication["draft_id"]:
                await tx(
                    "update voice_drafts set status='published', updated_at=now() "
                    "where id=:draft_id and status='open'",
                    {"draft_id": publication["draft_id"]},
                )
            return {"publication": publication, "voice": voices[0]}

        return await self._db.transaction(work)

    async def fail_publication(self, publication_id: str, body: Mapping[str, Any] | None) -> Row:
        """4xx from the product API: this publication is over; the draft stays open."""

        body = body or {}
        rows = await self._db.query(
            "update voice_publications set status='failed', attempts=attempts+1, "
            "last_error=:last_error, response=:response "
            "where id=:publication_id and status='pending' returning *",
            {
                "publication_id": publication_id,
                "last_error": _error_text(body.get("error")),
                "response": json_param(body.get("response")),
            },
        )
        if not rows:
            raise ApiError(409, NOT_PENDING)
        return rows[0]

    async def retryable_publication(
        self, publication_id: str, body: Mapping[str, Any] | None
    ) -> Row:
        """5xx or timeout: stays pending; a retry resends the same payload and key."""

        body = body or {}
        rows = await self._db.query(
            "update voice_publications set attempts=attempts+1, last_error=:last_error "
            "where id=:publication_id and status='pending' returning *",
            {"publication_id": publication_id, "last_error": _error_text(body.get("error"))},
        )
        if not rows:
            raise ApiError(409, NOT_PENDING)
        return rows[0]

    # ── retirement, snapshot, audition ───────────────────────────────────────

    async def prepare_retirement(self, raw_voice_id: Any) -> Row:
        voice_id = uuid_value(raw_voice_id, "voice_id")

        async def work(tx: Query) -> Row:
            voice = await _lock_voice(tx, voice_id)
            if await tx(
                "select id from voice_publications where voice_id=:voice_id and status='pending'",
                {"voice_id": voice_id},
            ):
                raise ApiError(409, PENDING_BLOCKS_RETIREMENT)
            if not voice["published_version"]:
                raise ApiError(409, NEVER_PUBLISHED)
            return voice

        return await self._db.transaction(work)

    async def mark_retired(self, raw_voice_id: Any) -> Row:
        voice_id = uuid_value(raw_voice_id, "voice_id")

        async def work(tx: Query) -> Row:
            voice = await _lock_voice(tx, voice_id)
            if not voice["published_version"]:
                raise ApiError(409, NEVER_PUBLISHED)
            if await tx(
                "select id from voice_publications where voice_id=:voice_id and status='pending'",
                {"voice_id": voice_id},
            ):
                raise ApiError(409, PENDING_BLOCKS_RETIREMENT)
            await tx(
                "update voice_publications set status='retired', retired_at=now() "
                "where voice_id=:voice_id and status='published'",
                {"voice_id": voice_id},
            )
            rows = await tx(
                "update voices set publication_status='inactive', updated_at=now() "
                "where id=:voice_id returning *",
                {"voice_id": voice_id},
            )
            return rows[0]

        return await self._db.transaction(work)

    # ── deletion ─────────────────────────────────────────────────────────────

    async def prepare_deletion(self, raw_voice_id: Any) -> Row:
        """Preflight for a hard delete. 404 unknown · 409 pending publication · 409 still active
        (retire first — the product API refuses the same way) · 409 an unfinished generation
        job (``awaiting_user``/``needs_attention`` can resume and would then 404 on the ledger).

        The returned row's ``published_version`` tells the caller whether the product API holds
        this Voice at all."""

        voice_id = uuid_value(raw_voice_id, "voice_id")

        async def work(tx: Query) -> Row:
            voice = await _lock_voice(tx, voice_id)
            if await tx(
                "select id from voice_publications where voice_id=:voice_id and status='pending'",
                {"voice_id": voice_id},
            ):
                raise ApiError(409, PENDING_BLOCKS_DELETION)
            if voice["publication_status"] == "active":
                raise ApiError(409, ACTIVE_BLOCKS_DELETION)
            if await tx(
                "select id from generation_jobs where voice_id=:voice_id "
                "and status<>all(CAST(:finished AS text[])) limit 1",
                {"voice_id": voice_id, "finished": list(FINISHED_JOB_STATUSES)},
            ):
                raise ApiError(409, OPEN_JOB_BLOCKS_DELETION)
            return voice

        return await self._db.transaction(work)

    async def delete_voice(self, raw_voice_id: Any) -> dict[str, Any]:
        """Hard delete of the whole production ledger of one Voice, in one transaction.

        What the caller needs afterwards is collected **before** the rows go: design session ids
        and generation job ids (their S3 prefixes) and every Fish ``provider_reference_id`` this
        Voice recorded (``voice_designs`` included — a clone whose ledger registration failed is
        recorded there and nowhere else). ``voice_designs.voice_id`` is ``on delete set null``, so
        it could not be found once the voice row is gone.

        A bare ``delete from voices`` fails: ``voice_emotion_models → voice_baselines`` is
        ``restrict`` and sibling cascades have no order. Children go in dependency order.
        """

        voice_id = uuid_value(raw_voice_id, "voice_id")

        async def work(tx: Query) -> dict[str, Any]:
            voice = await _lock_voice(tx, voice_id)
            params = {"voice_id": voice_id}
            design_ids = [
                str(row["id"])
                for row in await tx("select id from voice_designs where voice_id=:voice_id", params)
            ]
            job_ids = [
                row["id"]
                for row in await tx(
                    "select id from generation_jobs where voice_id=:voice_id", params
                )
            ]
            fish_candidates = [
                row["provider_reference_id"]
                for row in await tx(
                    "select provider_reference_id from voice_baselines "
                    "where voice_id=:voice_id and provider_reference_id is not null "
                    "union select provider_reference_id from voice_emotion_models "
                    "where voice_id=:voice_id and provider_reference_id is not null "
                    "union select provider_reference_id from voice_designs "
                    "where voice_id=:voice_id and provider_reference_id is not null",
                    params,
                )
            ]
            for table in (
                "voice_draft_emotions",
                "voice_emotion_models",
                "voice_publications",
                "voice_drafts",
                "voice_emotions",
                "voice_baselines",
                "voice_designs",
                "generation_jobs",
            ):
                await tx(f"delete from {table} where voice_id=:voice_id", params)
            await tx("delete from voices where id=:voice_id", params)
            return {
                "voice": voice,
                "design_ids": design_ids,
                "job_ids": job_ids,
                "fish_candidates": sorted(fish_candidates),
            }

        return await self._db.transaction(work)

    async def unreferenced_models(self, references: list[str]) -> list[str]:
        """Which of ``references`` no ledger row holds any more — safe to delete on Fish.

        Run **after** the deleting transaction committed: inside it, a ``voice_designs`` row with
        ``voice_id is null`` means "belongs to nobody", not "in use", so an in-transaction
        ``voice_id <> :voice_id`` filter would be wrong for that table."""

        if not references:
            return []
        rows = await self._db.query(
            "select distinct candidate from unnest(CAST(:references AS text[])) as candidate "
            "where not exists (select 1 from voice_baselines "
            "where provider_reference_id=candidate) "
            "and not exists (select 1 from voice_emotion_models "
            "where provider_reference_id=candidate) "
            "and not exists (select 1 from voice_designs "
            "where provider_reference_id=candidate) "
            "order by candidate",
            {"references": [js_string(reference) for reference in references]},
        )
        return [row["candidate"] for row in rows]

    async def published_snapshot(self, raw_voice_id: Any) -> Any:
        """Payload of the latest in-service publication; ``None`` if retired or never published."""

        rows = await self._db.query(
            "select payload from voice_publications where voice_id=:voice_id and "
            "status='published' "
            "order by version desc limit 1",
            {"voice_id": uuid_value(raw_voice_id, "voice_id")},
        )
        return rows[0]["payload"] if rows else None

    async def audition_target(
        self, raw_voice_id: Any, body: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        """A baseline or one candidate to listen to. Pending and rejected candidates are allowed
        (review), retired ones are not."""

        body = body or {}
        voice_id = uuid_value(raw_voice_id, "voice_id")
        baseline_id = body.get("baseline_id")
        model_id = body.get("emotion_model_id")
        if js_truthy(baseline_id) == js_truthy(model_id):
            raise ApiError(400, "provide exactly one of baseline_id or emotion_model_id")
        if js_truthy(baseline_id):
            rows = await self._db.query(
                "select id as baseline_id, provider_reference_id, version as baseline_version "
                "from voice_baselines where id=:baseline_id and voice_id=:voice_id and "
                "status<>'retired'",
                {"baseline_id": uuid_value(baseline_id, "baseline_id"), "voice_id": voice_id},
            )
            return (
                {**rows[0], "voice_id": voice_id, "kind": "baseline", "prosody": {}}
                if rows
                else None
            )
        rows = await self._db.query(
            """select m.id as emotion_model_id, m.version as emotion_model_version,
                      m.provider_reference_id, e.emotion, e.prosody
                 from voice_emotion_models m join voice_emotions e on e.id=m.voice_emotion_id
                where m.id=:model_id and m.voice_id=:voice_id and m.retired_at is null""",
            {"model_id": uuid_value(model_id, "emotion_model_id"), "voice_id": voice_id},
        )
        if not rows:
            return None
        row = rows[0]
        return {
            **row,
            "voice_id": voice_id,
            "kind": "emotion_model",
            "prosody": coalesce(row.get("prosody"), {}),
        }

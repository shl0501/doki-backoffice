"""VoiceLedgerRepository with a scripted executor (no Postgres)."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.api.errors import ApiError
from app.db.session import LockResult
from app.db.voice_ledger_repository import LOCK_BUSY, VoiceLedgerRepository
from tests.fakes import FakeExecutor, sequence

VOICE = "61a12029-bc92-4753-97b5-1eb3c71b962c"
BASELINE = "2928ef7b-4c8a-4746-a6a7-e69401731f1f"
OTHER_BASELINE = "3928ef7b-4c8a-4746-a6a7-e69401731f1f"
EMOTION = "6f605729-193c-40bc-b6c0-5d48007b5c16"
MODEL = "9396588a-2372-48a0-8d61-d33b7a369787"
DRAFT = "7a7f3c52-6b1e-4d9a-8c3f-1a1a1a1a1a10"
PUBLICATION = "0a7f3c52-6b1e-4d9a-8c3f-1a1a1a1a1a10"
JOB = "job-1"

LOCK_VOICE = r"^select \* from voices where id=:voice_id for update"


class UniqueViolation(Exception):
    sqlstate = "23505"


def ledger(db: FakeExecutor) -> VoiceLedgerRepository:
    return VoiceLedgerRepository(db)  # type: ignore[arg-type]


async def expect_error(status: int, work: Awaitable[Any], message: str | None = None) -> ApiError:
    with pytest.raises(ApiError) as raised:
        await work
    assert raised.value.status == status
    if message is not None:
        assert raised.value.message == message
    return raised.value


# ── validation ────────────────────────────────────────────────────────────────


async def test_ids_must_be_uuids_and_are_lower_cased() -> None:
    db = FakeExecutor()
    await expect_error(400, ledger(db).get_voice("not-a-uuid"), "voice_id must be a UUID")
    await ledger(db).get_voice(VOICE.upper())
    assert db.calls[0][1] == {"voice_id": VOICE}
    assert await ledger(db).get_baseline("x", BASELINE) is None


async def test_create_voice_validates_name_length_in_utf16_units_and_baseline() -> None:
    db = FakeExecutor()
    message = "name must be a non-empty string up to 64 characters"
    await expect_error(400, ledger(db).create_voice({"name": "😀" * 33, "baseline": {}}), message)
    await expect_error(400, ledger(db).create_voice({"name": "  ", "baseline": {}}), message)
    await expect_error(400, ledger(db).create_voice({"name": "V"}), "baseline is required")
    await expect_error(
        400,
        ledger(db).create_voice({"name": "V", "baseline": ["x"]}),
        "baseline.provider_reference_id must be a non-empty string up to 128 characters",
    )
    assert db.calls == []


async def test_create_voice_inserts_voice_and_first_baseline() -> None:
    db = (
        FakeExecutor()
        .on(r"^insert into voices", lambda _s, p: [{"id": p["id"], "name": p["name"]}])
        .on(r"^insert into voice_baselines", [{"version": 1}])
    )
    result = await ledger(db).create_voice(
        {"name": "  1-ai  ", "baseline": {"provider_reference_id": "ref-1"}, "created_by": "op"}
    )
    assert result["voice"]["name"] == "1-ai"
    assert db.transactions == 1
    _, baseline = db.calls[1]
    assert baseline["provider"] == "fish" and baseline["provenance"] == "{}"
    assert baseline["registered_by"] == "op" and baseline["provider_reference_id"] == "ref-1"


async def test_create_voice_language_defaults_to_ko_and_is_stored() -> None:
    # 한 Voice 는 언어 하나 — 생성 때 정한다. 화면 ③ 전의 생성 폼은 language 를 안 보내므로
    # 기본 ko 다.
    db = (
        FakeExecutor()
        .on(
            r"^insert into voices",
            lambda _s, p: [{"id": p["id"], "name": p["name"], "language": p["language"]}],
        )
        .on(r"^insert into voice_baselines", [{"version": 1}])
    )
    result = await ledger(db).create_voice(
        {"name": "1-ai", "baseline": {"provider_reference_id": "r"}}
    )
    assert result["voice"]["language"] == "ko"
    assert db.calls[0][1]["language"] == "ko"

    explicit = await ledger(db).create_voice(
        {"name": "1-ai-en", "language": "en", "baseline": {"provider_reference_id": "r"}}
    )
    assert explicit["voice"]["language"] == "en"


async def test_create_voice_rejects_a_malformed_language_tag_before_any_write() -> None:
    db = FakeExecutor()
    for bad in ("Korean", "KO", "ko_KR", "", 1):
        await expect_error(
            400,
            ledger(db).create_voice(
                {"name": "V", "language": bad, "baseline": {"provider_reference_id": "r"}}
            ),
            "language must be a language tag like ko, en, ja",
        )
    assert db.calls == []


async def test_create_voice_duplicate_name_is_409() -> None:
    db = FakeExecutor().on(r"^insert into voices", UniqueViolation())
    await expect_error(
        409,
        ledger(db).create_voice({"name": "1-ai", "baseline": {"provider_reference_id": "r"}}),
        "voice name already exists: 1-ai",
    )


async def test_upsert_emotion_checks_name_then_voice_then_fields() -> None:
    db = FakeExecutor()
    await expect_error(
        400, ledger(db).upsert_emotion(VOICE, "-x", {}), "emotion must match [a-z0-9][a-z0-9_-]*"
    )
    # Voice existence is checked before the body fields.
    await expect_error(404, ledger(db).upsert_emotion(VOICE, "happy", {"display_name": ""}))
    found = FakeExecutor().on(r"^select 1 from voices", [{"x": 1}])
    await expect_error(
        400,
        ledger(found).upsert_emotion(VOICE, "happy", {"labels": ["a", 1]}),
        "labels must be a string array",
    )


# ── candidates ────────────────────────────────────────────────────────────────


def candidate(**overrides: Any) -> dict[str, Any]:
    return {
        "emotion": "happy",
        "candidate_index": 0,
        "provider": "fish",
        "provider_reference_id": "candidate-audio-1",
        "title": "candidate-title",
        "gate": {"passed": True, "metrics": {"similarity": 0.97}},
        "stress": {"cases": ["long"], "passed": True},
        "acceptance": {"score": 0.94},
        "provenance": {"run_id": "run-1"},
        **overrides,
    }


def stored(**overrides: Any) -> dict[str, Any]:
    row = {
        "id": MODEL,
        "baseline_id": BASELINE,
        "provider": "fish",
        "provider_reference_id": "candidate-audio-1",
        "title": "candidate-title",
        "gate": {"metrics": {"similarity": 0.97}, "passed": True},
        "stress": {"passed": True, "cases": ["long"]},
        "acceptance": {"score": 0.94},
        "provenance": {"run_id": "run-1"},
        "review_status": "approved",
    }
    row.update(overrides)
    return row


def candidate_db(
    replay: list[dict[str, Any]] | None = None,
    baseline_ok: bool = True,
    language: str = "en",
) -> FakeExecutor:
    return (
        FakeExecutor()
        .on(LOCK_VOICE, [{"id": VOICE, "language": language}])
        .on(r"^select id from voice_baselines", [{"id": BASELINE}] if baseline_ok else [])
        .on(r"^select id from voice_emotions", [{"id": EMOTION}])
        .on(r"^select \* from voice_emotion_models where generation_job_id", replay or [])
        .on(r"^insert into voice_emotion_models", lambda _s, p: [{"id": "new", "version": 2}])
    )


def register(
    db: FakeExecutor, *candidates: dict[str, Any], baseline: str = BASELINE
) -> Awaitable[Any]:
    return ledger(db).register_candidates(
        VOICE, {"baseline_id": baseline, "generation_job_id": JOB, "candidates": list(candidates)}
    )


@pytest.mark.parametrize("index", [-1, 1.5, "0", True, None])
async def test_candidate_index_must_be_a_non_negative_integer(index: object) -> None:
    db = candidate_db()
    await expect_error(
        400,
        register(db, candidate(candidate_index=index)),
        "candidates[0].candidate_index must be a non-negative integer",
    )
    assert db.calls == []


async def test_registration_fills_a_missing_definition_from_the_language_defaults() -> None:
    db = candidate_db(language="en")
    await register(db, candidate())
    ((_sql, params),) = db.matching(r"^insert into voice_emotions")
    # The English defaults (labels are Fish tags; texts in the Voice's language) — and only a
    # name-only placeholder is overwritten on conflict.
    assert (params["display_name"], params["labels"][:2]) == ("Happy", ["happy", "excited"])
    assert params["default_cues"] == ["happy"] and "joy" in params["best_for"]
    assert "where voice_emotions.labels = '{}'" in _sql


async def test_registration_of_an_unknown_emotion_keeps_the_name_only_placeholder() -> None:
    db = candidate_db()
    await register(db, candidate(emotion="grumpy"))
    ((_sql, params),) = db.matching(r"^insert into voice_emotions")
    assert "labels" not in params and "do nothing" in _sql


async def test_hindi_registration_fills_a_localized_definition_without_approving_candidate() -> (
    None
):
    db = candidate_db(language="hi")
    await register(db, candidate())
    ((_sql, params),) = db.matching(r"^insert into voice_emotions")
    assert params["display_name"] == "खुशी"
    assert params["labels"][:2] == ["happy", "excited"]
    assert params["default_cues"] == ["happy"]
    assert "where voice_emotions.labels = '{}'" in _sql
    ((model_sql, _params),) = db.matching(r"^insert into voice_emotion_models")
    # Registration inherits the schema's pending default and never approves a candidate.
    assert "review_status" not in model_sql
    assert db.matching(r"^update voice_emotion_models") == []


async def test_candidates_are_required() -> None:
    await expect_error(400, register(candidate_db()), "candidates is required")


async def test_equal_replay_returns_the_stored_row_without_insert() -> None:
    db = candidate_db(replay=[stored()])
    # Same evidence with different key order is still an equal replay.
    (saved,) = await register(db, candidate())
    assert saved["id"] == MODEL and saved["emotion"] == "happy"
    assert saved["review_status"] == "approved"
    assert db.matching(r"^insert into voice_emotion_models") == []


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "another-provider"},
        {"provider_reference_id": "candidate-audio-2"},
        {"title": None},
        {"gate": {"passed": False}},
        {"stress": {"cases": ["long"], "passed": 1}},
        {"acceptance": {"score": 0.1}},
        {"provenance": {"run_id": "another-run"}},
    ],
)
async def test_changed_replay_is_409_and_rolls_back(change: dict[str, Any]) -> None:
    db = candidate_db(replay=[stored()])
    await expect_error(
        409,
        register(db, candidate(), candidate(**change)),
        "candidate replay conflicts with immutable registered content",
    )
    assert db.rolled_back == 1


async def test_replay_against_another_baseline_is_409() -> None:
    db = candidate_db(replay=[stored()])
    db.on(r"^select id from voice_baselines", [{"id": OTHER_BASELINE}])
    await expect_error(409, register(db, candidate(), baseline=OTHER_BASELINE))


async def test_foreign_baseline_is_400() -> None:
    db = candidate_db(baseline_ok=False)
    await expect_error(400, register(db, candidate()), "baseline_id does not belong to voice_id")


async def test_new_candidate_is_inserted_with_the_next_version() -> None:
    db = candidate_db()
    (saved,) = await register(db, candidate(provider=1, title=7))
    assert saved == {"id": "new", "version": 2, "emotion": "happy"}
    ((sql, params),) = db.matching(r"^insert into voice_emotion_models")
    assert "coalesce(max(version),0)+1" in sql
    assert params["provider"] == "1" and params["title"] == "7"
    assert json.loads(params["gate"]) == {"passed": True, "metrics": {"similarity": 0.97}}
    # happy is one of the lab's seven: the definition row comes from the language defaults and only
    # a name-only placeholder is overwritten (see test_registration_fills_a_missing_definition…).
    assert db.matching(r"^insert into voice_emotions .* on conflict \(voice_id,emotion\) do update")


# ── base candidate (production: base only) ────────────────────────────────────


def base_db(existing: list[dict[str, Any]] | None = None, baseline_ok: bool = True) -> FakeExecutor:
    baseline = {"id": BASELINE, "version": 1, "provider": "fish",
                "provider_reference_id": "base-ref", "title": "ko-F-1"}
    return (
        FakeExecutor()
        .on(LOCK_VOICE, [{"id": VOICE, "language": "ko"}])
        .on(r"^select \* from voice_baselines", [baseline] if baseline_ok else [])
        .on(r"^select id from voice_emotions", [{"id": EMOTION}])
        .on(r"^select \* from voice_emotion_models", existing or [])
        .on(r"^insert into voice_emotion_models", lambda _s, p: [{"id": "new", "version": 1, **p}])
    )


async def test_base_candidate_is_the_baseline_reference_approved_under_neutral() -> None:
    db = base_db()
    saved = await ledger(db).ensure_base_candidate(VOICE, BASELINE, {"reviewed_by": "op"})
    assert saved["created"] is True and saved["emotion"] == "neutral"
    ((sql, params),) = db.matching(r"^insert into voice_emotion_models")
    # 잡 없는 행 — 잡 id·후보 번호를 쓰지 않고, 들어 본 base 그대로라 승인으로 만든다.
    assert "generation_job_id" not in sql and "'approved'" in sql
    assert params["provider_reference_id"] == "base-ref" and params["title"] == "ko-F-1"
    assert params["reviewed_by"] == "op"
    assert json.loads(params["provenance"]) == {"source": "base_only", "baseline_version": 1}
    # 정의는 언어 기본값(ko neutral)으로 채운다 — 비어 있으면 제품이 발행을 400 으로 거절한다.
    ((_def_sql, definition),) = db.matching(r"^insert into voice_emotions")
    assert definition["emotion"] == "neutral" and definition["labels"]
    assert db.transactions == 1


async def test_base_candidate_is_idempotent_per_baseline() -> None:
    db = base_db(existing=[{"id": MODEL, "version": 1, "provider_reference_id": "base-ref"}])
    saved = await ledger(db).ensure_base_candidate(VOICE, BASELINE)
    assert saved == {"id": MODEL, "version": 1, "provider_reference_id": "base-ref",
                     "emotion": "neutral", "created": False}
    assert db.matching(r"^insert into voice_emotion_models") == []
    ((sql, params),) = db.matching(r"^select \* from voice_emotion_models")
    assert "generation_job_id is null" in sql and params["provider_reference_id"] == "base-ref"


async def test_base_candidate_for_a_foreign_baseline_is_404() -> None:
    db = base_db(baseline_ok=False)
    await expect_error(404, ledger(db).ensure_base_candidate(VOICE, BASELINE), "baseline not found")
    assert db.matching(r"^insert") == []


# ── review and pruning ────────────────────────────────────────────────────────


async def test_review_model_rules() -> None:
    db = FakeExecutor().on(r"^update voice_emotion_models", [{"id": MODEL}])
    await expect_error(400, ledger(db).review_model(MODEL, {"review_status": "done"}))
    await expect_error(
        400,
        ledger(db).review_model(MODEL, {"review_status": "rejected", "rejection_reason": ""}),
        "rejection_reason is required when rejected",
    )
    assert await ledger(db).review_model(MODEL, {"review_status": "approved"}) == {"id": MODEL}
    assert db.calls[-1][1]["reviewed_by"] is None


@pytest.mark.parametrize("body", [{"active": "false"}, {"active": None}, {"active": 0}])
async def test_update_model_active_must_be_boolean(body: dict[str, Any]) -> None:
    db = FakeExecutor()
    await expect_error(400, ledger(db).update_model(MODEL, body), "active must be a boolean")
    assert db.calls == []


async def test_update_model_retires_and_appends_the_reason() -> None:
    db = FakeExecutor().on(r"^update voice_emotion_models", [{"id": MODEL, "active": False}])
    result = await ledger(db).update_model(
        MODEL, {"active": False, "reason": "pruned: low score", "gate": {"passed": False}}
    )
    assert result == {"id": MODEL, "active": False}
    ((sql, params),) = db.calls
    assert (
        "retired_at = case when CAST(:active AS boolean) is false then coalesce(retired_at, now())"
        in sql
    )
    assert "concat_ws(' | ', notes, CAST(:reason AS text))" in sql
    assert params["active"] is False and params["notes"] is None
    assert params["reason"] == "pruned: low score" and params["gate"] == '{"passed":false}'
    assert params["battery"] is None

    missing = FakeExecutor()
    assert await ledger(missing).update_model(MODEL, {}) is None
    assert missing.calls[0][1]["active"] is None


# ── draft ─────────────────────────────────────────────────────────────────────


def draft_db(
    *, pending: bool = False, existing: list[dict[str, Any]] | None = None
) -> FakeExecutor:
    return (
        FakeExecutor()
        .on(LOCK_VOICE, [{"id": VOICE}])
        .on(r"^select id from voice_publications", [{"id": PUBLICATION}] if pending else [])
        .on(r"^select id from voice_baselines", [{"id": BASELINE}])
        .on(r"^select \* from voice_drafts", existing or [])
        .on(r"^update voice_drafts", lambda _s, p: [{"id": p["draft_id"], "revision": 3}])
        .on(r"^insert into voice_drafts", [{"id": DRAFT, "revision": 1}])
        .on(
            r"^select id,voice_emotion_id from voice_emotion_models",
            [{"id": MODEL, "voice_emotion_id": EMOTION}],
        )
    )


async def test_save_draft_rules() -> None:
    body = {"baseline_id": BASELINE, "emotion_model_ids": [MODEL]}
    await expect_error(
        400,
        ledger(draft_db()).save_draft(VOICE, {"baseline_id": BASELINE}),
        "emotion_model_ids must be an array",
    )
    await expect_error(
        409,
        ledger(draft_db(pending=True)).save_draft(VOICE, body),
        "draft cannot change while a publication is pending",
    )
    open_draft = [{"id": DRAFT, "revision": 2}]
    for expected in (3, True, "2"):
        await expect_error(
            409,
            ledger(draft_db(existing=open_draft)).save_draft(
                VOICE, {**body, "expected_revision": expected}
            ),
            "draft revision conflict",
        )
    await expect_error(
        409,
        ledger(draft_db()).save_draft(VOICE, {**body, "expected_revision": 1}),
        "draft revision conflict",
    )
    await expect_error(
        400,
        ledger(draft_db()).save_draft(VOICE, {**body, "emotion_model_ids": [MODEL, MODEL]}),
        "one model per emotion in a draft",
    )


async def test_save_draft_replaces_selection_and_bumps_revision() -> None:
    db = draft_db(existing=[{"id": DRAFT, "revision": 2}])
    body = {"baseline_id": BASELINE, "emotion_model_ids": [MODEL.upper()], "expected_revision": 2}
    result = await ledger(db).save_draft(VOICE, body)
    assert result == {"id": DRAFT, "revision": 3, "emotion_model_ids": [MODEL]}
    order = [sql.split(" ")[0] + " " + sql.split(" ")[1] for sql in db.sql()]
    assert order.index("delete from") < order.index("update voice_drafts")


# ── publication ───────────────────────────────────────────────────────────────


def publication_db(**overrides: Any) -> FakeExecutor:
    emotions = overrides.get(
        "emotions",
        [
            {
                "emotion": "happy",
                "display_name": "Happy",
                "voice_description": "bright",
                "labels": None,
                "best_for": ["x"],
                "avoid_for": [],
                "default_cues": ["smile"],
                "prosody": {},
                "model_id": MODEL,
                "model_version": 1,
                "model_provider": "fish",
                "model_reference_id": "ref-happy",
            },
            {
                "emotion": "sad",
                "display_name": "Sad",
                "voice_description": "low",
                "labels": ["l"],
                "best_for": [],
                "avoid_for": [],
                "default_cues": [],
                "prosody": None,
                "model_id": "m2",
                "model_version": 4,
                "model_provider": "fish",
                "model_reference_id": "ref-sad",
            },
        ],
    )
    return (
        FakeExecutor()
        .on(LOCK_VOICE, [{"id": VOICE, "name": "1-ai"}])
        .on(
            r"^select \* from voice_drafts",
            overrides.get("drafts", [{"id": DRAFT, "revision": 2, "baseline_id": BASELINE}]),
        )
        .on(r"^select id from voice_publications", overrides.get("pending", []))
        .on(r"^select m\.id from voice_draft_emotions", overrides.get("invalid", []))
        .on(r"^select e\.emotion", emotions)
        .on(
            r"^select \* from voice_baselines",
            [{"id": BASELINE, "version": 1, "provider": "fish", "provider_reference_id": "base"}],
        )
        .on(
            r"^insert into voice_publications", lambda _s, p: [{"id": p["id"], "status": "pending"}]
        )
    )


async def test_begin_publication_guards() -> None:
    await expect_error(
        400, ledger(publication_db(drafts=[])).begin_publication(VOICE, {}), "draft does not exist"
    )
    await expect_error(
        409,
        ledger(publication_db()).begin_publication(VOICE, {"expected_revision": 1}),
        "draft revision conflict",
    )
    await expect_error(
        409,
        ledger(publication_db(pending=[{"id": PUBLICATION}])).begin_publication(VOICE, {}),
        "a publication is already pending — retry it or wait",
    )
    await expect_error(
        400,
        ledger(publication_db(invalid=[{"id": MODEL}])).begin_publication(VOICE, {}),
        "draft contains an unapproved, inactive, or mixed-baseline model",
    )
    await expect_error(
        400,
        ledger(publication_db(emotions=[])).begin_publication(VOICE, {}),
        "publish requires at least one approved emotion model",
    )


async def test_begin_publication_builds_the_payload_snapshot() -> None:
    db = publication_db()
    result = await ledger(db).begin_publication(VOICE, {"expected_revision": 2})
    payload = result["payload"]
    assert result["publication"]["status"] == "pending"
    assert payload["source"] == {
        "publication_id": result["publication"]["id"],
        "draft_id": DRAFT,
        "draft_revision": 2,
    }
    assert "published_by" not in payload
    happy, sad = payload["emotions"]
    assert happy["labels"] == [] and happy["prosody"] == {}  # {} is truthy in JavaScript
    assert "prosody" not in sad
    assert happy["model"] == {
        "id": MODEL,
        "version": 1,
        "provider": "fish",
        "provider_reference_id": "ref-happy",
    }
    assert payload["baseline"] == {
        "id": BASELINE,
        "version": 1,
        "provider": "fish",
        "provider_reference_id": "base",
    }
    ((_, insert),) = db.matching(r"^insert into voice_publications")
    assert json.loads(insert["payload"]) == payload
    with_actor = await ledger(publication_db()).begin_publication(VOICE, {"published_by": "op"})
    assert with_actor["payload"]["published_by"] == "op"


async def test_complete_publication_rules() -> None:
    db = FakeExecutor()
    await expect_error(
        502,
        ledger(db).complete_publication(PUBLICATION, {"publication_status": "paused"}),
        "product API returned an unknown publication status",
    )
    assert db.calls == []
    await expect_error(
        409,
        ledger(db).complete_publication(
            PUBLICATION, {"publication_status": "active", "version": 1}
        ),
        "publication is not pending",
    )

    closing = (
        FakeExecutor()
        .on(
            r"^update voice_publications set status=:status",
            [{"id": PUBLICATION, "voice_id": VOICE, "draft_id": DRAFT}],
        )
        .on(r"^update voices", [{"id": VOICE, "publication_status": "inactive"}])
    )
    response = {"publication_status": "inactive", "version": 3, "voice_version_id": "vv"}
    result = await ledger(closing).complete_publication(PUBLICATION, response)
    assert result["voice"]["publication_status"] == "inactive"
    _, first = closing.calls[0]
    assert first["status"] == "retired" and first["version"] == 3
    assert closing.matching(r"set status='retired', retired_at=coalesce\(retired_at,now\(\)\)")
    assert closing.matching(r"^update voices")[0][1]["publication_status"] == "inactive"
    assert closing.matching(r"^update voice_drafts set status='published'")


async def test_fail_and_retryable_publication_truncate_errors_and_require_pending() -> None:
    db = FakeExecutor().on(r"^update voice_publications", lambda _s, p: [p])
    failed = await ledger(db).fail_publication(
        PUBLICATION, {"error": "x" * 2500, "response": {"s": 422}}
    )
    assert len(failed["last_error"]) == 2000 and failed["response"] == '{"s":422}'
    retry = await ledger(db).retryable_publication(PUBLICATION, {})
    assert retry["last_error"] == ""
    empty = FakeExecutor()
    await expect_error(
        409, ledger(empty).fail_publication(PUBLICATION, {}), "publication is not pending"
    )
    await expect_error(
        409, ledger(empty).retryable_publication(PUBLICATION, {}), "publication is not pending"
    )


async def test_retirement_guards_keep_the_legacy_check_order() -> None:
    def db() -> FakeExecutor:
        return (
            FakeExecutor()
            .on(LOCK_VOICE, [{"id": VOICE, "published_version": None}])
            .on(r"^select id from voice_publications", [{"id": PUBLICATION}])
        )

    pending = "pending publication must be retried before retirement"
    await expect_error(409, ledger(db()).prepare_retirement(VOICE), pending)
    await expect_error(409, ledger(db()).mark_retired(VOICE), "voice has never been published")


async def test_deletion_preflight_checks_pending_then_active_then_open_jobs() -> None:
    from app.db.voice_ledger_repository import (
        ACTIVE_BLOCKS_DELETION,
        OPEN_JOB_BLOCKS_DELETION,
        PENDING_BLOCKS_DELETION,
    )

    def db(status: str = "inactive", pending: bool = False, job: bool = False) -> FakeExecutor:
        return (
            FakeExecutor()
            .on(LOCK_VOICE, [{"id": VOICE, "publication_status": status, "published_version": 2}])
            .on(r"^select id from voice_publications", [{"id": PUBLICATION}] if pending else [])
            .on(r"^select id from generation_jobs", [{"id": JOB}] if job else [])
        )

    await expect_error(404, ledger(FakeExecutor()).prepare_deletion(VOICE), "voice not found")
    for blocked, message in (
        (db(pending=True), PENDING_BLOCKS_DELETION),
        (db(status="active"), ACTIVE_BLOCKS_DELETION),
        (db(job=True), OPEN_JOB_BLOCKS_DELETION),
    ):
        await expect_error(409, ledger(blocked).prepare_deletion(VOICE), message)
    # A never-published voice is deletable outright — no product row exists.
    ok = db(status="created")
    voice = await ledger(ok).prepare_deletion(VOICE)
    assert voice["publication_status"] == "created"
    # Only jobs that can still resume block; the finished statuses are excluded in SQL.
    ((_, params),) = ok.matching(r"from generation_jobs")
    assert params["finished"] == ["done", "failed", "cancelled"]


async def test_delete_voice_collects_before_deleting_children_in_dependency_order() -> None:
    db = (
        FakeExecutor()
        .on(LOCK_VOICE, [{"id": VOICE, "name": "V", "published_version": None}])
        .on(r"^select id from voice_designs", [{"id": DRAFT}])
        .on(r"^select id from generation_jobs", [{"id": JOB}])
        .on(
            r"^select provider_reference_id from voice_baselines",
            [{"provider_reference_id": "ref-b"}, {"provider_reference_id": "ref-a"}],
        )
    )
    removed = await ledger(db).delete_voice(VOICE)

    assert removed["voice"]["id"] == VOICE
    assert removed["design_ids"] == [DRAFT]
    assert removed["job_ids"] == [JOB]
    assert removed["fish_candidates"] == ["ref-a", "ref-b"]
    assert db.transactions == 1
    deletes = [sql for sql in db.sql() if sql.startswith("delete from")]
    # voice_emotion_models → voice_baselines and voice_draft_emotions → voice_emotion_models are
    # `restrict`, so children go strictly before what they point at; the voice row goes last.
    assert deletes == [
        "delete from voice_draft_emotions where voice_id=:voice_id",
        "delete from voice_emotion_models where voice_id=:voice_id",
        "delete from voice_publications where voice_id=:voice_id",
        "delete from voice_drafts where voice_id=:voice_id",
        "delete from voice_emotions where voice_id=:voice_id",
        "delete from voice_baselines where voice_id=:voice_id",
        "delete from voice_designs where voice_id=:voice_id",
        "delete from generation_jobs where voice_id=:voice_id",
        "delete from voices where id=:voice_id",
    ]
    # Everything is collected before the first delete.
    first_delete = db.sql().index(deletes[0])
    assert all(not sql.startswith("delete") for sql in db.sql()[:first_delete])
    assert len(db.sql()[:first_delete]) == 4  # lock + designs + jobs + references


async def test_unreferenced_models_binds_a_text_array_and_skips_an_empty_list() -> None:
    db = FakeExecutor().on(r"from unnest", [{"candidate": "ref-a"}])
    assert await ledger(db).unreferenced_models(["ref-a", "ref-b"]) == ["ref-a"]
    assert db.calls[0][1] == {"references": ["ref-a", "ref-b"]}
    assert await ledger(FakeExecutor()).unreferenced_models([]) == []


async def test_audition_target() -> None:
    db = (
        FakeExecutor()
        .on(r"from voice_baselines", [{"baseline_id": BASELINE, "provider_reference_id": "r"}])
        .on(r"from voice_emotion_models", [{"emotion_model_id": MODEL, "prosody": None}])
    )
    message = "provide exactly one of baseline_id or emotion_model_id"
    await expect_error(400, ledger(db).audition_target(VOICE, {}), message)
    await expect_error(
        400,
        ledger(db).audition_target(VOICE, {"baseline_id": BASELINE, "emotion_model_id": MODEL}),
        message,
    )
    baseline = await ledger(db).audition_target(VOICE, {"baseline_id": BASELINE})
    assert baseline == {
        "baseline_id": BASELINE,
        "provider_reference_id": "r",
        "voice_id": VOICE,
        "kind": "baseline",
        "prosody": {},
    }
    model = await ledger(db).audition_target(VOICE, {"emotion_model_id": MODEL})
    assert model["kind"] == "emotion_model" and model["prosody"] == {}


async def test_get_voice_assembles_draft_published_and_history() -> None:
    publications = [
        {"id": "p-new", "status": "failed", "payload": {"emotions": []}},
        {
            "id": PUBLICATION,
            "status": "published",
            "version": 1,
            "voice_version_id": "vv",
            "published_at": "t",
            "baseline_id": BASELINE,
            "payload": {
                "emotions": [
                    {"emotion": "happy", "model": {"id": MODEL, "provider_reference_id": "ref"}}
                ]
            },
        },
    ]
    db = (
        FakeExecutor()
        .on(r"^select \* from voices where", [{"id": VOICE, "name": "1-ai"}])
        .on(r"^select \* from voice_drafts", [{"id": DRAFT, "revision": 2}])
        .on(
            r"^select de\.draft_id",
            [
                {
                    "draft_id": DRAFT,
                    "voice_emotion_id": EMOTION,
                    "emotion": "happy",
                    "emotion_model_id": MODEL,
                },
                {
                    "draft_id": "stale",
                    "voice_emotion_id": "e2",
                    "emotion": "sad",
                    "emotion_model_id": "m2",
                },
            ],
        )
        .on(r"from voice_publications", publications)
    )
    voice = await ledger(db).get_voice(VOICE)
    assert voice is not None
    assert voice["draft"] == {
        "id": DRAFT,
        "revision": 2,
        "emotions": [{"voice_emotion_id": EMOTION, "emotion": "happy", "emotion_model_id": MODEL}],
    }
    assert voice["published"]["publication_id"] == PUBLICATION
    assert voice["published"]["emotions"] == [
        {"emotion": "happy", "emotion_model_id": MODEL, "provider_reference_id": "ref"}
    ]
    assert all("payload" not in row for row in voice["publications"])
    assert await ledger(FakeExecutor()).get_voice(VOICE) is None


# ── publication lock ──────────────────────────────────────────────────────────


class FakeLocks:
    def __init__(self, locked: bool) -> None:
        self.locked = locked
        self.keys: list[str] = []
        self.session = FakeExecutor()

    async def with_session_advisory_lock(
        self, lock_key: str, work: Callable[[Any], Awaitable[Any]]
    ) -> LockResult[Any]:
        self.keys.append(lock_key)
        if not self.locked:
            return LockResult(locked=False)
        return LockResult(locked=True, value=await work(self.session))


async def test_publication_lock_contention_is_409_without_running_the_work() -> None:
    locks = FakeLocks(locked=False)
    ran: list[bool] = []

    async def work(_scoped: VoiceLedgerRepository) -> None:
        ran.append(True)

    with pytest.raises(ApiError) as raised:
        await VoiceLedgerRepository(FakeExecutor(), locks).with_publication_lock(
            VOICE.upper(), work
        )  # type: ignore[arg-type]
    assert (raised.value.status, raised.value.message) == (409, LOCK_BUSY)
    assert ran == [] and locks.keys == [f"voice-publication:{VOICE}"]


async def test_publication_lock_scopes_the_ledger_to_the_pinned_session() -> None:
    locks = FakeLocks(locked=True)
    locks.session.on(r"^select \* from voice_publications", [{"id": PUBLICATION}])
    pool = FakeExecutor()

    async def work(scoped: VoiceLedgerRepository) -> Any:
        return await scoped.get_publication(VOICE, PUBLICATION)

    result = await VoiceLedgerRepository(pool, locks).with_publication_lock(VOICE, work)  # type: ignore[arg-type]
    assert result == {"id": PUBLICATION}
    assert pool.calls == [] and len(locks.session.calls) == 1


async def test_publication_lock_needs_a_lock_provider() -> None:
    async def work(_scoped: VoiceLedgerRepository) -> None:
        return None

    with pytest.raises(RuntimeError):
        await ledger(FakeExecutor()).with_publication_lock(VOICE, work)


async def test_published_snapshot_and_sequence_helper() -> None:
    db = FakeExecutor().on(r"^select payload", sequence([{"payload": {"name": "1-ai"}}], []))
    assert await ledger(db).published_snapshot(VOICE) == {"name": "1-ai"}
    assert await ledger(db).published_snapshot(VOICE) is None


# ── human-readable labels ─────────────────────────────────────────────────────


async def test_create_voice_keeps_the_service_name_and_the_fish_labels() -> None:
    db = (
        FakeExecutor()
        .on(r"^insert into voices", lambda _s, p: [{"id": p["id"], **p}])
        .on(r"^insert into voice_baselines", lambda _s, p: [{"version": 1, **p}])
    )
    created = await ledger(db).create_voice({
        "name": "ko-F-1", "display_name": " 따뜻한 여성 ", "description": "",
        "baseline": {"provider_reference_id": "r", "provider_title": "ko-F-1"},
    })
    assert created["voice"]["display_name"] == "따뜻한 여성"
    assert created["voice"]["description"] is None
    assert created["baseline"]["provider_title"] == "ko-F-1"
    assert created["baseline"]["provider_description"] is None


async def test_labels_are_length_checked_before_any_write() -> None:
    db = FakeExecutor()
    await expect_error(
        400,
        ledger(db).create_voice(
            {"name": "V", "display_name": "가" * 65, "baseline": {"provider_reference_id": "r"}}
        ),
        "display_name must be a string up to 64 characters",
    )
    assert db.calls == []


async def test_update_voice_labels_replaces_both_and_404s_for_an_unknown_voice() -> None:
    db = FakeExecutor().on(r"^update voices set display_name", sequence([{"id": VOICE}], []))
    row = await ledger(db).update_voice_labels(VOICE, {"display_name": "맑은 여성"})
    assert row == {"id": VOICE}
    assert db.calls[0][1] == {"voice_id": VOICE, "display_name": "맑은 여성", "description": None}
    await expect_error(404, ledger(db).update_voice_labels(VOICE, {}), "voice not found")


async def test_set_baseline_provider_labels_targets_the_voice_baseline() -> None:
    db = FakeExecutor().on(r"^update voice_baselines", sequence([{"id": BASELINE}], []))
    await ledger(db).set_baseline_provider_labels(
        VOICE, BASELINE, {"provider_title": "t", "provider_description": None}
    )
    assert db.calls[0][1]["baseline_id"] == BASELINE
    await expect_error(
        404, ledger(db).set_baseline_provider_labels(VOICE, BASELINE, {}), "baseline not found"
    )


def test_the_publish_payload_carries_the_labels_when_the_rows_have_them() -> None:
    from app.db.voice_ledger_rules import build_payload

    payload = build_payload(
        voice={"name": "ko-F-1", "language": "ko", "display_name": "따뜻한 여성",
               "description": None},
        baseline={"id": BASELINE, "version": 1, "provider": "fish", "provider_reference_id": "r",
                  "provider_title": "ko-F-1", "provider_description": "20대 초반"},
        emotions=[], publication_id=PUBLICATION, draft={"id": DRAFT, "revision": 1},
        published_by=None,
    )
    assert (payload["display_name"], payload["description"]) == ("따뜻한 여성", None)
    assert payload["baseline"]["provider_title"] == "ko-F-1"
    assert payload["baseline"]["provider_description"] == "20대 초반"
    # 컬럼이 없는 입력(옛 parity golden)은 키를 싣지 않는다.
    old = build_payload(voice={"name": "1-ai"}, baseline={}, emotions=[],
                        publication_id=PUBLICATION, draft={}, published_by=None)
    assert "display_name" not in old and "provider_title" not in old["baseline"]

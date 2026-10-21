"""VoiceLedgerRepository against a disposable PostgreSQL database.

Ports the ledger cases of ``backoffice/backend/tests/pg-voices.integration.test.mjs`` plus the
publication advisory-lock behaviour (contention 409, pinned connection, no open transaction).
"""

import asyncio
import copy
import uuid
from typing import Any

import pytest

from app.api.errors import ApiError
from app.db.session import Database
from app.db.voice_ledger_repository import LOCK_BUSY, VoiceLedgerRepository
from tests.pg.conftest import open_transactions


def ledger_for(database: Database) -> VoiceLedgerRepository:
    return VoiceLedgerRepository(database, database)


async def make_voice(
    ledger: VoiceLedgerRepository, name: str = "Ledger Test Voice"
) -> dict[str, Any]:
    return await ledger.create_voice(
        {
            "name": f"{name} {uuid.uuid4()}"[:64],
            "baseline": {"provider": "fish", "provider_reference_id": f"baseline-{uuid.uuid4()}"},
        }
    )


def candidate(**overrides: Any) -> dict[str, Any]:
    return {
        "emotion": "happy",
        "candidate_index": 0,
        "provider": "fish",
        "provider_reference_id": "candidate-audio-1",
        "title": "candidate-title",
        "gate": {"passed": True, "metrics": {"similarity": 0.97, "noise": 0.01}},
        "stress": {"cases": ["long", "punctuation"], "passed": True},
        "acceptance": {"score": 0.94, "samples": [{"line": "hello", "passed": True}]},
        "provenance": {"run_id": "run-1", "final_gate": {"passed": True, "score": 0.97}},
        **overrides,
    }


async def register_approved(
    ledger: VoiceLedgerRepository,
    voice_id: str,
    baseline_id: str,
    *,
    job_id: str | None = None,
    value: dict[str, Any] | None = None,
) -> dict[str, Any]:
    value = value or candidate()
    await ledger.upsert_emotion(
        voice_id,
        value["emotion"],
        {
            "display_name": "Happy",
            "voice_description": "Bright, warm, and optimistic delivery",
            "labels": ["bright"],
            "best_for": ["celebration"],
            "avoid_for": ["grief"],
            "default_cues": ["smile"],
            "prosody": {"speed": 1.05},
        },
    )
    (model,) = await ledger.register_candidates(
        voice_id,
        {
            "baseline_id": baseline_id,
            "generation_job_id": job_id or f"job-{uuid.uuid4()}",
            "candidates": [value],
        },
    )
    reviewed = await ledger.review_model(
        model["id"], {"review_status": "approved", "reviewed_by": "integration-test"}
    )
    assert reviewed is not None
    return reviewed


async def expect_status(status: int, awaitable: Any) -> None:
    with pytest.raises(ApiError) as raised:
        await awaitable
    assert raised.value.status == status


async def ready_publication(ledger: VoiceLedgerRepository, name: str) -> dict[str, Any]:
    created = await make_voice(ledger, name)
    voice, baseline = created["voice"], created["baseline"]
    model = await register_approved(ledger, voice["id"], baseline["id"])
    draft = await ledger.save_draft(
        voice["id"], {"baseline_id": baseline["id"], "emotion_model_ids": [model["id"]]}
    )
    return {"voice": voice, "baseline": baseline, "model": model, "draft": draft}


def active_response(version: int = 1) -> dict[str, Any]:
    return {
        "version": version,
        "voice_version_id": str(uuid.uuid4()),
        "publication_status": "active",
    }


async def test_save_draft_compare_and_swap_survives_publication(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    created = await make_voice(ledger, "Draft CAS")
    voice_id, baseline_id = created["voice"]["id"], created["baseline"]["id"]
    model = await register_approved(ledger, voice_id, baseline_id)
    body = {"baseline_id": baseline_id, "emotion_model_ids": [model["id"]]}
    first = await ledger.save_draft(voice_id, {**body, "expected_revision": None})
    matching = await ledger.save_draft(voice_id, {**body, "expected_revision": first["revision"]})
    assert matching["revision"] == first["revision"] + 1

    await expect_status(
        409,
        ledger.save_draft(
            voice_id, {**body, "emotion_model_ids": [], "expected_revision": first["revision"]}
        ),
    )
    still_open = await ledger.get_voice(voice_id)
    assert still_open is not None and still_open["draft"]["revision"] == matching["revision"]
    assert [entry["emotion_model_id"] for entry in still_open["draft"]["emotions"]] == [model["id"]]

    begun = await ledger.begin_publication(
        voice_id, {"expected_revision": matching["revision"], "published_by": "it"}
    )
    await ledger.complete_publication(begun["publication"]["id"], active_response())
    await expect_status(
        409, ledger.save_draft(voice_id, {**body, "expected_revision": matching["revision"]})
    )
    open_state = await owner.fetchrow(
        """select
             (select count(*)::int from voice_drafts where voice_id=$1 and status='open') as drafts,
             (select count(*)::int from voice_draft_emotions de join voice_drafts d on
               d.id=de.draft_id
                where d.voice_id=$1 and d.status='open') as selections""",
        uuid.UUID(voice_id),
    )
    assert dict(open_state) == {"drafts": 0, "selections": 0}
    unconditional = await ledger.save_draft(voice_id, {**body, "expected_revision": None})
    assert unconditional["revision"] == 1


async def test_base_candidate_publishes_the_baseline_as_the_one_neutral_profile(
    database: Database,
) -> None:
    # 현행 생성 방식(base 하나): 잡 없이 baseline 의 Fish ref 가 승인된 neutral 후보가 되고,
    # 그 후보 하나로 초안·발행 payload 가 선다.
    ledger = ledger_for(database)
    created = await make_voice(ledger, "Base Only")
    voice, baseline = created["voice"], created["baseline"]

    first = await ledger.ensure_base_candidate(voice["id"], baseline["id"], {"reviewed_by": "it"})
    again = await ledger.ensure_base_candidate(voice["id"], baseline["id"])
    assert first["created"] is True and again["created"] is False
    assert again["id"] == first["id"]
    assert first["generation_job_id"] is None and first["candidate_index"] is None
    assert (first["review_status"], first["reviewed_by"]) == ("approved", "it")
    assert first["provider_reference_id"] == baseline["provider_reference_id"]

    draft = await ledger.save_draft(
        voice["id"], {"baseline_id": baseline["id"], "emotion_model_ids": [first["id"]]}
    )
    begun = await ledger.begin_publication(voice["id"], {"expected_revision": draft["revision"]})
    (emotion,) = begun["payload"]["emotions"]
    assert emotion["emotion"] == "neutral"
    assert emotion["model"]["provider_reference_id"] == baseline["provider_reference_id"]
    # 제품 API 가 비어 있으면 거절하는 분류 근거가 ko 기본값으로 차 있다.
    assert all(emotion[key] for key in ("labels", "best_for", "avoid_for", "default_cues"))


async def test_candidate_replay_is_immutable(database: Database) -> None:
    ledger = ledger_for(database)
    created = await make_voice(ledger, "Candidate Replay")
    voice_id, baseline_id = created["voice"]["id"], created["baseline"]["id"]
    alternate = await ledger.add_baseline(voice_id, {"provider_reference_id": "baseline-two"})
    assert alternate["version"] == 2
    job_id = f"job-{uuid.uuid4()}"
    approved = await register_approved(ledger, voice_id, baseline_id, job_id=job_id)

    def stored_model(detail: dict[str, Any]) -> dict[str, Any]:
        return next(model for model in detail["emotion_models"] if model["id"] == approved["id"])

    original = stored_model(await ledger.get_voice(voice_id))  # type: ignore[arg-type]
    replay_body = {"baseline_id": baseline_id, "generation_job_id": job_id}
    (equal,) = await ledger.register_candidates(
        voice_id,
        {
            **replay_body,
            "candidates": [
                candidate(
                    gate={"metrics": {"noise": 0.01, "similarity": 0.97}, "passed": True},
                    stress={"passed": True, "cases": ["long", "punctuation"]},
                    acceptance={"samples": [{"passed": True, "line": "hello"}], "score": 0.94},
                    provenance={"final_gate": {"score": 0.97, "passed": True}, "run_id": "run-1"},
                )
            ],
        },
    )
    assert equal["id"] == original["id"] and equal["review_status"] == "approved"
    assert equal["reviewed_by"] == "integration-test"
    assert (equal["created_at"], equal["reviewed_at"]) == (
        original["created_at"],
        original["reviewed_at"],
    )

    conflicting = [
        ({"provider": "another-provider"}, baseline_id),
        ({"provider_reference_id": "candidate-audio-2"}, baseline_id),
        ({}, alternate["id"]),
        ({"title": "changed-title"}, baseline_id),
        ({"gate": {"passed": False}}, baseline_id),
        ({"stress": {"passed": False}}, baseline_id),
        ({"acceptance": {"score": 0.1}}, baseline_id),
        ({"provenance": {"run_id": "another-run"}}, baseline_id),
    ]
    for change, replay_baseline in conflicting:
        await expect_status(
            409,
            ledger.register_candidates(
                voice_id,
                {
                    "baseline_id": replay_baseline,
                    "generation_job_id": job_id,
                    "candidates": [candidate(**change)],
                },
            ),
        )
    unchanged = stored_model(await ledger.get_voice(voice_id))  # type: ignore[arg-type]
    for key in (
        "review_status",
        "provider_reference_id",
        "gate",
        "stress",
        "acceptance",
        "provenance",
        "created_at",
        "reviewed_at",
    ):
        assert unchanged[key] == original[key]

    (new_identity,) = await ledger.register_candidates(
        voice_id,
        {
            **replay_body,
            "candidates": [candidate(candidate_index=1, provider_reference_id="candidate-audio-2")],
        },
    )
    assert new_identity["id"] != original["id"]
    assert new_identity["version"] == original["version"] + 1
    assert new_identity["review_status"] == "pending" and new_identity["reviewed_at"] is None


async def test_bulk_conflict_rolls_back_earlier_inserts(database: Database) -> None:
    ledger = ledger_for(database)
    created = await make_voice(ledger, "Candidate Rollback")
    voice_id, baseline_id = created["voice"]["id"], created["baseline"]["id"]
    job_id = f"job-{uuid.uuid4()}"
    approved = await register_approved(ledger, voice_id, baseline_id, job_id=job_id)
    await expect_status(
        409,
        ledger.register_candidates(
            voice_id,
            {
                "baseline_id": baseline_id,
                "generation_job_id": job_id,
                "candidates": [
                    candidate(
                        emotion="calm", candidate_index=1, provider_reference_id="calm-audio"
                    ),
                    candidate(provider_reference_id="conflicting-audio"),
                ],
            },
        ),
    )
    detail = await ledger.get_voice(voice_id)
    assert detail is not None
    assert [model["id"] for model in detail["emotion_models"]] == [approved["id"]]
    assert detail["emotion_models"][0]["provider_reference_id"] == "candidate-audio-1"
    assert not any(emotion["emotion"] == "calm" for emotion in detail["emotions"])


async def test_same_voice_and_baseline_invariants(database: Database, owner: Any) -> None:
    import asyncpg

    ledger = ledger_for(database)
    one = await make_voice(ledger, "Invariant One")
    two = await make_voice(ledger, "Invariant Two")
    one_id, one_baseline = one["voice"]["id"], one["baseline"]["id"]
    second_baseline = await ledger.add_baseline(
        one_id, {"provider_reference_id": "one-baseline-two"}
    )
    model_one = await register_approved(ledger, one_id, one_baseline)
    other_baseline_model = await register_approved(
        ledger,
        one_id,
        second_baseline["id"],
        value=candidate(emotion="calm", provider_reference_id="calm-other-baseline"),
    )
    await expect_status(
        400,
        ledger.register_candidates(
            one_id,
            {
                "baseline_id": two["baseline"]["id"],
                "generation_job_id": "job-x",
                "candidates": [candidate()],
            },
        ),
    )
    draft = await ledger.save_draft(
        one_id, {"baseline_id": one_baseline, "emotion_model_ids": [model_one["id"]]}
    )
    await expect_status(
        400,
        ledger.save_draft(
            one_id,
            {
                "baseline_id": one_baseline,
                "emotion_model_ids": [other_baseline_model["id"]],
                "expected_revision": draft["revision"],
            },
        ),
    )
    unchanged = await ledger.get_voice(one_id)
    assert unchanged is not None and unchanged["draft"]["revision"] == draft["revision"]

    tx = owner.transaction()
    await tx.start()
    try:
        foreign = await owner.fetchval(
            "insert into voice_drafts (voice_id,baseline_id) values ($1,$2) returning id",
            uuid.UUID(two["voice"]["id"]),
            uuid.UUID(two["baseline"]["id"]),
        )
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await owner.execute(
                """insert into voice_draft_emotions
                (voice_id,baseline_id,draft_id,voice_emotion_id,emotion_model_id)
                   values ($1,$2,$3,$4,$5)""",
                uuid.UUID(two["voice"]["id"]),
                uuid.UUID(two["baseline"]["id"]),
                foreign,
                uuid.UUID(model_one["voice_emotion_id"]),
                uuid.UUID(model_one["id"]),
            )
    finally:
        await tx.rollback()


async def test_publication_transitions_keep_the_payload(database: Database) -> None:
    ledger = ledger_for(database)
    prepared = await ready_publication(ledger, "Publication State")
    voice_id = prepared["voice"]["id"]
    first = await ledger.begin_publication(
        voice_id, {"expected_revision": prepared["draft"]["revision"], "published_by": "publisher"}
    )
    assert (first["publication"]["status"], first["publication"]["attempts"]) == ("pending", 0)
    payload = copy.deepcopy(first["payload"])

    retry = await ledger.retryable_publication(
        first["publication"]["id"], {"error": "temporary upstream outage"}
    )
    assert (retry["status"], retry["attempts"], retry["last_error"]) == (
        "pending",
        1,
        "temporary upstream outage",
    )
    assert retry["payload"] == payload
    fetched = await ledger.get_publication(voice_id, first["publication"]["id"])
    assert fetched is not None and fetched["payload"] == payload

    failed = await ledger.fail_publication(
        first["publication"]["id"], {"error": "rejected", "response": {"status": 422}}
    )
    assert (failed["status"], failed["attempts"]) == ("failed", 2) and failed["payload"] == payload
    assert (await ledger.get_voice(voice_id))["draft"]["status"] == "open"  # type: ignore[index]

    second = await ledger.begin_publication(
        voice_id, {"expected_revision": prepared["draft"]["revision"]}
    )
    assert second["publication"]["id"] != first["publication"]["id"]
    completed = await ledger.complete_publication(second["publication"]["id"], active_response(7))
    assert completed["publication"]["status"] == "published"
    assert (completed["voice"]["publication_status"], completed["voice"]["published_version"]) == (
        "active",
        7,
    )
    detail = await ledger.get_voice(voice_id)
    assert detail is not None and detail["draft"] is None
    assert detail["published"]["version"] == 7
    assert await ledger.published_snapshot(voice_id) == second["payload"]


async def test_pending_publication_freezes_the_draft(database: Database) -> None:
    ledger = ledger_for(database)
    prepared = await ready_publication(ledger, "Pending Draft Freeze")
    voice_id, revision = prepared["voice"]["id"], prepared["draft"]["revision"]
    begun = await ledger.begin_publication(voice_id, {"expected_revision": revision})
    await expect_status(
        409,
        ledger.save_draft(
            voice_id,
            {
                "baseline_id": prepared["baseline"]["id"],
                "emotion_model_ids": [],
                "expected_revision": revision,
            },
        ),
    )
    await expect_status(409, ledger.begin_publication(voice_id, {}))
    listed = next(v for v in await ledger.list_voices() if v["id"] == voice_id)
    assert listed["pending_publication_id"] == begun["publication"]["id"]
    assert (listed["baseline_count"], listed["model_count"], listed["draft_revision"]) == (
        1,
        1,
        revision,
    )
    completed = await ledger.complete_publication(begun["publication"]["id"], active_response())
    assert completed["publication"]["status"] == "published"


async def test_delayed_failure_updates_cannot_touch_terminal_publications(
    database: Database,
) -> None:
    ledger = ledger_for(database)
    published = await ready_publication(ledger, "Terminal Published")
    voice_id = published["voice"]["id"]
    begun = await ledger.begin_publication(
        voice_id, {"expected_revision": published["draft"]["revision"]}
    )
    publication_id = begun["publication"]["id"]
    await ledger.complete_publication(publication_id, active_response())
    await expect_status(409, ledger.fail_publication(publication_id, {"error": "delayed 4xx"}))
    await expect_status(
        409, ledger.retryable_publication(publication_id, {"error": "delayed timeout"})
    )
    await expect_status(409, ledger.complete_publication(publication_id, active_response(2)))
    terminal = await ledger.get_publication(voice_id, publication_id)
    assert terminal is not None and (
        terminal["status"],
        terminal["attempts"],
        terminal["last_error"],
    ) == ("published", 0, None)

    retired_voice = await ledger.mark_retired(voice_id)
    assert retired_voice["publication_status"] == "inactive"
    await expect_status(409, ledger.fail_publication(publication_id, {"error": "after retire"}))
    terminal = await ledger.get_publication(voice_id, publication_id)
    assert terminal is not None and terminal["status"] == "retired"
    assert await ledger.published_snapshot(voice_id) is None

    fresh = await make_voice(ledger, "Never Published")
    await expect_status(409, ledger.prepare_retirement(fresh["voice"]["id"]))


async def test_update_model_retires_once_and_appends_reasons(database: Database) -> None:
    ledger = ledger_for(database)
    created = await make_voice(ledger, "Pruning")
    voice_id, baseline_id = created["voice"]["id"], created["baseline"]["id"]
    model = await register_approved(ledger, voice_id, baseline_id)

    first = await ledger.update_model(model["id"], {"active": False, "reason": "low similarity"})
    assert first is not None and first["active"] is False and first["retired_at"] is not None
    assert first["notes"] == "low similarity"
    second = await ledger.update_model(
        model["id"], {"active": False, "reason": "stress failed", "battery": {"ok": False}}
    )
    assert second is not None and second["retired_at"] == first["retired_at"]
    assert second["notes"] == "low similarity | stress failed" and second["battery"] == {
        "ok": False
    }
    assert await ledger.audition_target(voice_id, {"emotion_model_id": model["id"]}) is None

    restored = await ledger.update_model(
        model["id"], {"active": True, "reason": "ignored when active"}
    )
    assert (
        restored is not None
        and restored["retired_at"] is None
        and restored["notes"] == "low similarity | stress failed"
    )
    replaced = await ledger.update_model(model["id"], {"notes": "reset"})
    assert replaced is not None and replaced["notes"] == "reset" and replaced["active"] is True
    target = await ledger.audition_target(voice_id, {"emotion_model_id": model["id"]})
    assert target is not None and target["prosody"] == {"speed": 1.05}
    assert await ledger.update_model(str(uuid.uuid4()), {"active": False}) is None


async def test_duplicate_voice_name_is_409(database: Database) -> None:
    ledger = ledger_for(database)
    body = {"name": "Unique Name", "baseline": {"provider_reference_id": "ref"}}
    await ledger.create_voice(body)
    await expect_status(409, ledger.create_voice(body))


async def test_voice_language_is_stored_defaults_to_ko_and_is_checked_by_the_schema(
    database: Database,
) -> None:
    # 한 Voice 는 언어 하나 — 생성 때 정한다. 스키마 CHECK 가 문법을 지키고, 목록·상세·발행 몸통이
    # 같은 값을 든다.
    ledger = ledger_for(database)
    default = (await make_voice(ledger, "Lang Default"))["voice"]
    english = await ledger.create_voice(
        {
            "name": f"Lang English {uuid.uuid4()}"[:64],
            "language": "en",
            "baseline": {"provider_reference_id": f"baseline-{uuid.uuid4()}"},
        }
    )
    assert default["language"] == "ko"
    assert english["voice"]["language"] == "en"
    listed = {row["id"]: row["language"] for row in await ledger.list_voices()}
    assert listed[default["id"]] == "ko" and listed[english["voice"]["id"]] == "en"
    detail = await ledger.get_voice(english["voice"]["id"])
    assert detail is not None and detail["language"] == "en"

    # 저장소 검사를 우회해도 스키마의 voices_language_check 가 막는다.
    with pytest.raises(Exception, match="voices_language_check"):
        await database.query(
            "update voices set language='Korean' where id=:id", {"id": default["id"]}
        )


async def test_publication_lock_contention_is_409_and_holds_no_transaction(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    one = (await make_voice(ledger, "Lock One"))["voice"]["id"]
    two = (await make_voice(ledger, "Lock Two"))["voice"]["id"]
    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold(scoped: VoiceLedgerRepository) -> str:
        # Short local transactions run on the pinned connection ...
        await scoped.add_baseline(one, {"provider_reference_id": "added-under-lock"})
        assert (await scoped.get_voice(one)) is not None
        # ... and nothing stays open while the "remote call" waits.
        assert await open_transactions(owner) == 0
        assert (
            await owner.fetchval(
                "select count(*)::int from pg_locks where locktype='advisory' and granted"
            )
            == 1
        )
        entered.set()
        await release.wait()
        return "held"

    async def noop(_scoped: VoiceLedgerRepository) -> str:
        return "ran"

    holder = asyncio.create_task(ledger.with_publication_lock(one, hold))
    await asyncio.wait_for(entered.wait(), timeout=10)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        with pytest.raises(ApiError) as raised:
            await ledger.with_publication_lock(one, noop)
        assert (raised.value.status, raised.value.message) == (409, LOCK_BUSY)
        assert loop.time() - started < 2, "contention must not wait for the lock"
        assert await ledger.with_publication_lock(two, noop) == "ran"
    finally:
        release.set()
    assert await holder == "held"
    assert await ledger.with_publication_lock(one, noop) == "ran"
    assert await owner.fetchval("select count(*)::int from pg_locks where locktype='advisory'") == 0


async def test_lock_is_released_when_the_work_fails(database: Database) -> None:
    ledger = ledger_for(database)
    voice_id = (await make_voice(ledger, "Lock Failure"))["voice"]["id"]

    async def failing(_scoped: VoiceLedgerRepository) -> None:
        raise RuntimeError("remote failure")

    async def noop(_scoped: VoiceLedgerRepository) -> str:
        return "again"

    with pytest.raises(RuntimeError):
        await ledger.with_publication_lock(voice_id, failing)
    assert await ledger.with_publication_lock(voice_id, noop) == "again"


async def test_losing_the_lock_session_fails_the_work_and_frees_the_voice(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    prepared = await ready_publication(ledger, "Lost Lock")
    voice_id = prepared["voice"]["id"]

    async def lose_session(scoped: VoiceLedgerRepository) -> None:
        pid = await owner.fetchval("select pid from pg_locks where locktype='advisory' and granted")
        assert await owner.fetchval("select pg_terminate_backend($1)", pid) is True
        await asyncio.sleep(0.5)
        await scoped.begin_publication(voice_id, {})

    with pytest.raises(Exception) as raised:
        await ledger.with_publication_lock(voice_id, lose_session)
    assert not isinstance(raised.value, ApiError)

    async def publish(scoped: VoiceLedgerRepository) -> dict[str, Any]:
        return await scoped.begin_publication(voice_id, {})

    begun = await ledger.with_publication_lock(voice_id, publish)
    assert begun["publication"]["status"] == "pending"


async def test_registration_fills_emotion_definitions_per_language(database: Database) -> None:
    ledger = ledger_for(database)
    made = await ledger.create_voice(
        {
            "name": f"defaults {uuid.uuid4()}"[:64],
            "language": "ja",
            "baseline": {"provider": "fish", "provider_reference_id": f"b-{uuid.uuid4()}"},
        }
    )
    voice_id, baseline_id = made["voice"]["id"], made["baseline"]["id"]
    # A definition a person already wrote is never touched; a placeholder from an older
    # registration (name only, no evidence) is filled like a missing one.
    await ledger.upsert_emotion(
        voice_id, "sad", {"display_name": "직접 쓴 슬픔", "labels": ["sad"]}
    )
    await database.query(
        "insert into voice_emotions (voice_id,emotion,display_name,voice_description) "
        "values (:voice_id,'angry','angry','angry')",
        {"voice_id": voice_id},
    )

    await ledger.register_candidates(
        voice_id,
        {
            "baseline_id": baseline_id,
            "generation_job_id": f"job-{uuid.uuid4()}",
            "candidates": [
                candidate(emotion="happy", candidate_index=0),
                candidate(emotion="sad", candidate_index=1),
                candidate(emotion="angry", candidate_index=2),
                candidate(emotion="grumpy", candidate_index=3),
            ],
        },
    )

    rows = {
        row["emotion"]: row
        for row in await database.query(
            "select * from voice_emotions where voice_id=:voice_id", {"voice_id": voice_id}
        )
    }
    assert rows["happy"]["display_name"] == "喜び" and rows["happy"]["default_cues"] == ["happy"]
    assert rows["happy"]["labels"][0] == "happy" and rows["happy"]["best_for"][0] == "喜び"
    assert rows["sad"]["display_name"] == "직접 쓴 슬픔" and rows["sad"]["best_for"] == []
    assert rows["angry"]["display_name"] == "怒り" and rows["angry"]["labels"][0] == "angry"
    assert rows["grumpy"]["display_name"] == "grumpy" and rows["grumpy"]["labels"] == []

"""Hard delete of a Voice against a disposable PostgreSQL database.

What only a real database can prove: that the explicit child-first delete order clears the
``restrict`` foreign keys (``voice_emotion_models → voice_baselines``, ``voice_draft_emotions →
voice_emotion_models``) a bare cascade trips over, that nothing of the Voice survives in any
table, that the name becomes free again, and that the survivor query keeps a Fish reference
another Voice still holds.
"""

import uuid
from typing import Any

import pytest

from app.api.errors import ApiError
from app.db.session import Database
from app.db.voice_ledger_repository import (
    ACTIVE_BLOCKS_DELETION,
    OPEN_JOB_BLOCKS_DELETION,
    PENDING_BLOCKS_DELETION,
    VoiceLedgerRepository,
)
from tests.pg.conftest import open_transactions
from tests.pg.test_pg_voice_ledger import (
    active_response,
    candidate,
    expect_status,
    ledger_for,
    make_voice,
    ready_publication,
    register_approved,
)

LEDGER_TABLES = (
    "voice_baselines",
    "voice_emotions",
    "voice_emotion_models",
    "voice_drafts",
    "voice_draft_emotions",
    "voice_publications",
    "voice_designs",
    "generation_jobs",
)


async def rows_for(owner: Any, voice_id: str) -> dict[str, int]:
    counts = {
        table: await owner.fetchval(
            f"select count(*)::int from {table} where voice_id=$1", uuid.UUID(voice_id)
        )
        for table in LEDGER_TABLES
    }
    counts["voices"] = await owner.fetchval(
        "select count(*)::int from voices where id=$1", uuid.UUID(voice_id)
    )
    return counts


async def add_design(owner: Any, voice_id: str, reference: str) -> str:
    design_id = str(uuid.uuid4())
    await owner.execute(
        "insert into voice_designs (id, voice_id, instruction, seed, status, provider_reference_id)"
        " values ($1, $2, 'warm narrator', 7, 'cloned', $3)",
        uuid.UUID(design_id),
        uuid.UUID(voice_id),
        reference,
    )
    return design_id


async def add_job(owner: Any, voice_id: str, status: str) -> str:
    job_id = str(uuid.uuid4())
    await owner.execute(
        "insert into generation_jobs (id, status, config_set, voice_id) values ($1, $2, 'v1', $3)",
        job_id,
        status,
        uuid.UUID(voice_id),
    )
    return job_id


async def publish_and_retire(ledger: VoiceLedgerRepository, name: str) -> dict[str, Any]:
    published = await ready_publication(ledger, name)
    voice_id = published["voice"]["id"]
    begun = await ledger.begin_publication(
        voice_id, {"expected_revision": published["draft"]["revision"]}
    )
    await ledger.complete_publication(begun["publication"]["id"], active_response(1))
    # Still active: the ledger refuses, exactly like the product API does.
    with pytest.raises(ApiError, match=ACTIVE_BLOCKS_DELETION):
        await ledger.prepare_deletion(voice_id)
    await ledger.mark_retired(voice_id)
    return published


async def test_delete_removes_the_whole_graph_frees_the_name_and_keeps_shared_fish_models(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    published = await publish_and_retire(ledger, "Delete Me")
    voice_id, name = published["voice"]["id"], published["voice"]["name"]
    baseline_ref = published["baseline"]["provider_reference_id"]
    design_id = await add_design(owner, voice_id, "design-clone-ref")
    job_id = await add_job(owner, voice_id, "done")
    # Another Voice holding the same Fish model as this one's candidate.
    other = await make_voice(ledger, "Keeps The Model")
    await register_approved(
        ledger,
        other["voice"]["id"],
        other["baseline"]["id"],
        value=candidate(provider_reference_id="candidate-audio-1"),
    )

    before = await rows_for(owner, voice_id)
    assert before["voices"] == 1 and all(count >= 1 for count in before.values()), before

    voice = await ledger.prepare_deletion(voice_id)
    assert voice["published_version"] == 1
    removed = await ledger.delete_voice(voice_id)

    assert removed["voice"]["id"] == voice_id
    assert removed["design_ids"] == [design_id]
    assert removed["job_ids"] == [job_id]
    assert removed["fish_candidates"] == sorted(
        {baseline_ref, "candidate-audio-1", "design-clone-ref"}
    )
    after = await rows_for(owner, voice_id)
    assert after == dict.fromkeys(after, 0), after
    # The other Voice is untouched and still pins the shared model.
    assert (await rows_for(owner, other["voice"]["id"]))["voice_emotion_models"] == 1
    assert await ledger.unreferenced_models(removed["fish_candidates"]) == sorted(
        {baseline_ref, "design-clone-ref"}
    )
    # The name is free again, a second delete is 404, and no transaction was left open.
    reused = await ledger.create_voice(
        {"name": name, "baseline": {"provider_reference_id": "fresh-ref"}}
    )
    assert reused["voice"]["name"] == name
    await expect_status(404, ledger.delete_voice(voice_id))
    await expect_status(404, ledger.prepare_deletion(voice_id))
    assert await open_transactions(owner) == 0


async def test_delete_under_the_publication_lock_then_a_never_published_voice(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    published = await publish_and_retire(ledger, "Locked Delete")
    voice_id = published["voice"]["id"]

    async def work(scoped: VoiceLedgerRepository) -> dict[str, Any]:
        await scoped.prepare_deletion(voice_id)
        return await scoped.delete_voice(voice_id)

    removed = await ledger.with_publication_lock(voice_id, work)
    assert removed["voice"]["id"] == voice_id
    assert (await rows_for(owner, voice_id))["voices"] == 0
    assert await owner.fetchval("select count(*)::int from pg_locks where locktype='advisory'") == 0

    # Never published: no product row exists, so the ledger alone deletes it outright.
    fresh = await make_voice(ledger, "Never Published")
    fresh_id = fresh["voice"]["id"]
    voice = await ledger.prepare_deletion(fresh_id)
    assert voice["published_version"] is None and voice["publication_status"] == "created"
    removed = await ledger.delete_voice(fresh_id)
    assert removed["fish_candidates"] == [fresh["baseline"]["provider_reference_id"]]
    assert (await rows_for(owner, fresh_id))["voices"] == 0


async def test_deletion_preflight_blocks_pending_publications_and_open_jobs(
    database: Database, owner: Any
) -> None:
    ledger = ledger_for(database)
    published = await ready_publication(ledger, "Blocked Delete")
    voice_id = published["voice"]["id"]
    begun = await ledger.begin_publication(
        voice_id, {"expected_revision": published["draft"]["revision"]}
    )
    with pytest.raises(ApiError, match=PENDING_BLOCKS_DELETION):
        await ledger.prepare_deletion(voice_id)
    await ledger.fail_publication(begun["publication"]["id"], {"error": "refused"})

    # A job that can still resume blocks; finished ones do not.
    open_job = await add_job(owner, voice_id, "awaiting_user")
    with pytest.raises(ApiError, match=OPEN_JOB_BLOCKS_DELETION):
        await ledger.prepare_deletion(voice_id)
    await owner.execute("update generation_jobs set status='cancelled' where id=$1", open_job)
    await add_job(owner, voice_id, "failed")
    await add_job(owner, voice_id, "done")
    assert (await ledger.prepare_deletion(voice_id))["id"] == voice_id
    removed = await ledger.delete_voice(voice_id)
    assert len(removed["job_ids"]) == 3
    assert (await rows_for(owner, voice_id))["generation_jobs"] == 0

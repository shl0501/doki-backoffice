"""The two-phase publication state machine, its retry reconciliation and the retire guard.

Everything is driven by recording fakes — no database, no network. What these pin is the order
(local pending row, then the remote call outside the transaction, then the local close), which
ledger method each remote outcome selects, and that the per-voice lock wraps the whole thing.
"""

from typing import Any

import pytest

from app.api.errors import ApiError
from app.clients.api_svc import NOT_CONFIGURED, VoiceCharacter, VoiceUsageUnavailable
from app.clients.voice_svc import VoiceSvcError
from app.db.voice_ledger_repository import LOCK_BUSY
from app.services.voice_publisher import (
    NOT_CONFIRMED,
    UNKNOWN_STATUS,
    PublishError,
    VoiceInUseError,
    VoicePublisher,
)
from tests.route_fakes import PUBLICATION_ID, VOICE_ID, CallLog, Stub

PAYLOAD = {
    "name": "1-ai",
    "baseline": {},
    "emotions": [],
    "source": {"publication_id": PUBLICATION_ID},
}
PENDING = {
    "id": PUBLICATION_ID,
    "voice_id": VOICE_ID,
    "status": "pending",
    "payload": PAYLOAD,
}


RETIRED_VOICE = {
    "id": VOICE_ID,
    "name": "1-ai",
    "publication_status": "inactive",
    "published_version": 3,
}
NEVER_PUBLISHED_VOICE = {
    **RETIRED_VOICE,
    "publication_status": "created",
    "published_version": None,
}
REMOVED = {
    "voice": RETIRED_VOICE,
    "design_ids": ["d-1"],
    "job_ids": ["j-1", "j-2"],
    "fish_candidates": ["fish-base", "fish-happy", "fish-shared"],
}


def completed(publication_id: Any, response: Any) -> dict[str, Any]:
    return {
        "publication": {
            "id": publication_id,
            "version": response.get("version"),
            "voice_version_id": response.get("voice_version_id"),
            "published_at": "now",
        },
        "voice": {"id": VOICE_ID, "published_version": response.get("version")},
    }


def ledger_stub(log: CallLog, **overrides: Any) -> Stub:
    methods: dict[str, Any] = {
        "begin_publication": {"publication": PENDING, "payload": PAYLOAD},
        "complete_publication": completed,
        "fail_publication": {"id": PUBLICATION_ID, "status": "failed"},
        "retryable_publication": {"id": PUBLICATION_ID, "status": "pending"},
        "get_publication": PENDING,
        "prepare_retirement": {"id": VOICE_ID, "publication_status": "active"},
        "mark_retired": {"id": VOICE_ID, "publication_status": "inactive"},
        "prepare_deletion": RETIRED_VOICE,
        "delete_voice": REMOVED,
        "unreferenced_models": ["fish-base", "fish-happy"],
        **overrides,
    }
    stub = Stub(log, "ledger", **methods)
    if "with_publication_lock" not in stub.__dict__["_methods"]:
        # The real repository hands the work a ledger bound to the locked connection.
        stub.script(with_publication_lock=lambda _voice_id, work: work(stub))
    return stub


def upstream_error(status: int | None, body: str | None = "nope") -> VoiceSvcError:
    if status is None:
        return VoiceSvcError("제품 API 에 닿지 못했습니다", status=502)
    return VoiceSvcError(
        f"제품 API {status}: {body}", status=502, upstream_status=status, upstream_body=body
    )


def publisher(
    log: CallLog,
    *,
    ledger: Any = None,
    api_svc: Any = "unused",
    objects: Any = "unused",
    fish_api_key: str | None = "fish-key",
    delete_model: Any = "unused",
    **voice_svc: Any,
) -> VoicePublisher:
    if api_svc == "unused":
        api_svc = Stub(log, "api_svc", voice_characters=[])
    if objects == "unused":
        objects = Stub(log, "objects", delete_prefix={"listed": 1, "failed": []})
    if delete_model == "unused":
        delete_model = Stub(log, "fish", delete_voice_model=None).delete_voice_model
    return VoicePublisher(
        ledger if ledger is not None else ledger_stub(log),
        Stub(log, "voice_svc", **voice_svc),
        api_svc,
        objects=objects,
        fish_api_key=fish_api_key,
        delete_model=delete_model,
    )


# ── construction ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("ledger", "voice_svc"), [(None, object()), (object(), None)])
def test_both_collaborators_are_required(ledger: Any, voice_svc: Any) -> None:
    with pytest.raises(ValueError, match="requires ledger and voice_svc"):
        VoicePublisher(ledger, voice_svc)


# ── publish ──────────────────────────────────────────────────────────────────


async def test_publish_writes_pending_sends_then_records_the_version() -> None:
    log = CallLog()
    service = publisher(log, publish={"voice_id": VOICE_ID, "version": 3, "voice_version_id": "vv"})
    result = await service.publish(VOICE_ID, {"expected_revision": 2, "published_by": "me"})

    assert log.names == [
        "ledger.with_publication_lock",
        "ledger.begin_publication",
        "voice_svc.publish",
        "ledger.complete_publication",
    ]
    assert log.args("ledger.begin_publication")[1] == {
        "expected_revision": 2,
        "published_by": "me",
    }
    # The pending row's id is the idempotency key, and the payload goes out byte for byte.
    assert log.args("voice_svc.publish")[:2] == (VOICE_ID, PAYLOAD)
    assert log.calls[2].kwargs == {"idempotency_key": PUBLICATION_ID}
    assert result["publication"] == {
        "id": PUBLICATION_ID,
        "version": 3,
        "voice_version_id": "vv",
        "published_at": "now",
        "replayed": False,
    }
    assert result["voice"]["published_version"] == 3


async def test_publish_without_a_body_passes_nulls_and_reads_replayed_loosely() -> None:
    log = CallLog()
    service = publisher(log, publish={"version": 1, "voice_version_id": "vv", "replayed": "yes"})
    result = await service.publish(VOICE_ID)

    assert log.args("ledger.begin_publication")[1] == {
        "expected_revision": None,
        "published_by": None,
    }
    assert result["publication"]["replayed"] is True


async def test_a_4xx_closes_the_publication_as_failed() -> None:
    log = CallLog()
    service = publisher(log, publish=upstream_error(400, "emotions must be a non-empty array"))
    with pytest.raises(PublishError) as raised:
        await service.publish(VOICE_ID)

    assert log.names[-1] == "ledger.fail_publication"
    assert log.args("ledger.fail_publication")[1] == {
        "error": "제품 API 400: emotions must be a non-empty array",
        "response": {"upstream_status": 400, "body": "emotions must be a non-empty array"},
    }
    error = raised.value
    assert (error.status, error.upstream_status, error.outcome) == (502, 400, "failed")
    assert error.publication_id == PUBLICATION_ID
    assert error.message.startswith("제품 API 가 발행을 거절했습니다 (400):")


async def test_a_language_mismatch_409_closes_the_publication_as_failed() -> None:
    # 제품이 Voice 의 언어를 첫 발행으로 고정했다 — 다른 언어로 발행하면 409 language_mismatch 이고,
    # 다른 4xx 처럼 재시도 없이 failed 로 닫힌다(다른 언어면 새 Voice 를 만들어야 한다).
    log = CallLog()
    service = publisher(log, publish=upstream_error(409, "language_mismatch"))
    with pytest.raises(PublishError) as raised:
        await service.publish(VOICE_ID)

    assert log.names[-1] == "ledger.fail_publication"
    assert log.args("ledger.fail_publication")[1]["response"] == {
        "upstream_status": 409,
        "body": "language_mismatch",
    }
    assert (raised.value.status, raised.value.upstream_status, raised.value.outcome) == (
        502,
        409,
        "failed",
    )
    assert "language_mismatch" in raised.value.message


@pytest.mark.parametrize("status", [500, 503, 600, 399, None])
async def test_anything_but_a_4xx_leaves_the_publication_pending(status: int | None) -> None:
    log = CallLog()
    service = publisher(log, publish=upstream_error(status))
    with pytest.raises(PublishError) as raised:
        await service.publish(VOICE_ID)

    assert log.names[-1] == "ledger.retryable_publication"
    error = raised.value
    assert (error.status, error.message, error.outcome) == (502, NOT_CONFIRMED, "pending")
    assert error.upstream_status == status


@pytest.mark.parametrize("method", ["fail_publication", "retryable_publication"])
async def test_a_terminal_ledger_row_propagates_its_own_409(method: str) -> None:
    log = CallLog()
    conflict = ApiError(409, "publication is not pending")
    status = 400 if method == "fail_publication" else 503
    service = publisher(
        log, ledger=ledger_stub(log, **{method: conflict}), publish=upstream_error(status)
    )
    with pytest.raises(ApiError) as raised:
        await service.publish(VOICE_ID)
    assert raised.value is conflict


async def test_a_refused_draft_never_reaches_the_product_api() -> None:
    log = CallLog()
    service = publisher(
        log,
        ledger=ledger_stub(log, begin_publication=ApiError(400, "draft does not exist")),
        publish={},
    )
    with pytest.raises(ApiError, match="draft does not exist"):
        await service.publish(VOICE_ID)
    assert log.names == ["ledger.with_publication_lock", "ledger.begin_publication"]


async def test_lock_contention_is_409_before_any_remote_effect() -> None:
    log = CallLog()
    busy = ledger_stub(log, with_publication_lock=ApiError(409, LOCK_BUSY))
    service = publisher(log, ledger=busy, publish={})

    for call in (
        service.publish(VOICE_ID),
        service.retry(VOICE_ID, PUBLICATION_ID),
        service.retire(VOICE_ID),
        service.delete(VOICE_ID),
    ):
        with pytest.raises(ApiError) as raised:
            await call
        assert (raised.value.status, raised.value.message) == (409, LOCK_BUSY)
    assert log.names == ["ledger.with_publication_lock"] * 4


# ── retry ────────────────────────────────────────────────────────────────────


def remote_history(*entries: dict[str, Any], status: str = "active") -> dict[str, Any]:
    return {"publication_status": status, "versions": list(entries)}


async def test_a_lost_response_is_reconciled_without_sending_again() -> None:
    log = CallLog()
    service = publisher(
        log,
        published=remote_history(
            {"id": "vv-old", "version": 1, "source": {"publication_id": "other"}},
            {"id": "vv-9", "version": 2, "source": {"publication_id": PUBLICATION_ID}},
        ),
        publish={},
    )
    result = await service.retry(VOICE_ID, PUBLICATION_ID)

    assert log.names == [
        "ledger.with_publication_lock",
        "ledger.get_publication",
        "voice_svc.published",
        "ledger.complete_publication",
    ]
    assert log.args("ledger.complete_publication")[1] == {
        "voice_id": VOICE_ID,
        "voice_version_id": "vv-9",
        "version": 2,
        "publication_status": "active",
        "replayed": True,
    }
    assert result["publication"]["replayed"] is True


@pytest.mark.parametrize(
    "history",
    [
        upstream_error(404, "voice not found"),  # never published: normal
        upstream_error(500),  # remote failure resurfaces on the resend
        remote_history(
            {"id": "x", "version": 1, "source": {"publication_id": "other"}}, status="inactive"
        ),
    ],
)
async def test_a_publication_the_remote_does_not_know_is_sent_again(history: Any) -> None:
    log = CallLog()
    service = publisher(log, published=history, publish={"version": 4, "voice_version_id": "vv4"})
    result = await service.retry(VOICE_ID, PUBLICATION_ID)

    assert log.names[-2:] == ["voice_svc.publish", "ledger.complete_publication"]
    # The same payload under the same idempotency key.
    assert log.args("voice_svc.publish")[:2] == (VOICE_ID, PAYLOAD)
    assert result["publication"]["version"] == 4
    assert result["publication"]["replayed"] is False


async def test_a_resend_that_is_refused_ends_as_failed() -> None:
    log = CallLog()
    service = publisher(log, published=upstream_error(404), publish=upstream_error(409, "conflict"))
    with pytest.raises(PublishError) as raised:
        await service.retry(VOICE_ID, PUBLICATION_ID)

    assert log.names[-1] == "ledger.fail_publication"
    assert (raised.value.outcome, raised.value.upstream_status) == ("failed", 409)


async def test_an_unreachable_product_api_keeps_the_publication_pending() -> None:
    log = CallLog()
    service = publisher(log, published=VoiceSvcError("ECONNREFUSED", status=502))
    with pytest.raises(PublishError) as raised:
        await service.retry(VOICE_ID, PUBLICATION_ID)

    assert log.names[-1] == "ledger.retryable_publication"
    assert log.args("ledger.retryable_publication")[1] == {"error": "ECONNREFUSED"}
    assert (raised.value.status, raised.value.outcome) == (502, "pending")
    assert raised.value.message.startswith("제품 API 에 닿지 못했습니다")


@pytest.mark.parametrize("status", ["weird", None, 7])
async def test_an_unknown_remote_status_is_named_not_swallowed(status: Any) -> None:
    """Intentional change: the JS raised this inside its own `catch` and reported the generic
    "could not reach" 502, so an operator could not tell a dead product API from one answering
    something unknown. The status is named now, in the error and in ``last_error``."""

    log = CallLog()
    service = publisher(log, published={"publication_status": status, "versions": []})
    with pytest.raises(PublishError) as raised:
        await service.retry(VOICE_ID, PUBLICATION_ID)

    expected = f"{UNKNOWN_STATUS}: {status}" if status is not None else f"{UNKNOWN_STATUS}: null"
    assert raised.value.message == expected
    assert (raised.value.status, raised.value.outcome) == (502, "pending")
    assert log.args("ledger.retryable_publication")[1] == {"error": expected}
    assert not log.called("voice_svc.publish")


async def test_a_publication_that_is_not_pending_or_absent_never_calls_the_remote() -> None:
    log = CallLog()
    done = publisher(
        log,
        ledger=ledger_stub(log, get_publication={"id": PUBLICATION_ID, "status": "published"}),
        published={},
    )
    with pytest.raises(PublishError) as conflict:
        await done.retry(VOICE_ID, PUBLICATION_ID)
    assert (conflict.value.status, conflict.value.message) == (
        409,
        "publication is published, not pending",
    )

    missing = publisher(log, ledger=ledger_stub(log, get_publication=None), published={})
    with pytest.raises(PublishError) as gone:
        await missing.retry(VOICE_ID, PUBLICATION_ID)
    assert (gone.value.status, gone.value.message) == (404, "publication not found")
    assert not log.called("voice_svc.published")


# ── retire ───────────────────────────────────────────────────────────────────


async def test_retire_checks_locally_then_the_guard_then_the_remote() -> None:
    log = CallLog()
    service = publisher(log, retire={"voice_id": VOICE_ID, "publication_status": "inactive"})
    result = await service.retire(VOICE_ID)

    assert log.names == [
        "ledger.with_publication_lock",
        "ledger.prepare_retirement",
        "api_svc.voice_characters",
        "voice_svc.retire",
        "ledger.mark_retired",
    ]
    assert result["voice"]["publication_status"] == "inactive"


async def test_a_voice_the_product_api_never_published_is_409() -> None:
    log = CallLog()
    service = publisher(log, retire=upstream_error(404))
    with pytest.raises(PublishError) as raised:
        await service.retire(VOICE_ID)

    assert (raised.value.status, raised.value.message) == (
        409,
        "제품 API 에 발행된 적 없는 Voice 입니다.",
    )
    assert not log.called("ledger.mark_retired")


@pytest.mark.parametrize("status", [500, None])
async def test_another_remote_retire_failure_is_502_without_touching_the_ledger(
    status: int | None,
) -> None:
    log = CallLog()
    service = publisher(log, retire=upstream_error(status, "boom"))
    with pytest.raises(PublishError) as raised:
        await service.retire(VOICE_ID)

    assert raised.value.status == 502
    assert raised.value.upstream_status == status
    assert raised.value.message.startswith("제품 API retire 실패:")
    assert not log.called("ledger.mark_retired")


async def test_a_local_preflight_failure_stops_before_the_guard() -> None:
    log = CallLog()
    service = publisher(
        log,
        ledger=ledger_stub(log, prepare_retirement=ApiError(409, "voice has never been published")),
        retire={},
    )
    with pytest.raises(ApiError, match="never been published"):
        await service.retire(VOICE_ID)
    assert log.names == ["ledger.with_publication_lock", "ledger.prepare_retirement"]


# ── retire guard (plan item (c)) ─────────────────────────────────────────────


async def test_characters_still_using_the_voice_block_the_retire() -> None:
    log = CallLog()
    characters = [VoiceCharacter(id=7, name="루나", handle="luna"), VoiceCharacter(id=9)]
    service = publisher(log, api_svc=Stub(log, "api_svc", voice_characters=characters), retire={})
    with pytest.raises(VoiceInUseError) as raised:
        await service.retire(VOICE_ID)

    assert raised.value.status == 409
    assert [character.id for character in raised.value.characters] == [7, 9]
    assert "루나, 9" in raised.value.message
    assert not log.called("voice_svc.retire")


@pytest.mark.parametrize(
    ("api_svc", "status"),
    [
        (None, 503),
        ("refused", 502),
        ("unreachable", 502),
    ],
)
async def test_a_guard_that_cannot_confirm_fails_closed(api_svc: Any, status: int) -> None:
    log = CallLog()
    failures = {
        "refused": VoiceUsageUnavailable(
            "api-svc 가 이 Voice 를 쓰는 캐릭터를 확인해 주지 않았습니다 (401).",
            status=502,
            upstream_status=401,
        ),
        "unreachable": VoiceUsageUnavailable(
            "api-svc 에 닿지 못해 이 Voice 를 쓰는 캐릭터를 확인할 수 없습니다: timeout",
            status=502,
        ),
    }
    client = None if api_svc is None else Stub(log, "api_svc", voice_characters=failures[api_svc])
    service = publisher(log, api_svc=client, retire={})

    with pytest.raises(ApiError) as raised:
        await service.retire(VOICE_ID)

    assert raised.value.status == status
    assert not isinstance(raised.value, VoiceInUseError)
    assert not log.called("voice_svc.retire")
    assert not log.called("ledger.mark_retired")
    if api_svc is None:
        assert raised.value.message == NOT_CONFIGURED


# ── delete ───────────────────────────────────────────────────────────────────


async def test_delete_of_a_published_voice_goes_product_first_then_ledger_then_objects() -> None:
    log = CallLog()
    service = publisher(
        log, delete={"voice_id": VOICE_ID, "deleted": True, "published_openings": 2}
    )
    result = await service.delete(VOICE_ID)

    assert log.names == [
        "ledger.with_publication_lock",
        "ledger.prepare_deletion",
        "api_svc.voice_characters",
        "voice_svc.delete",
        "ledger.delete_voice",
        "objects.delete_prefix",
        "objects.delete_prefix",
        "objects.delete_prefix",
    ]
    # Prefixes come from the ids collected before the rows went, never from a bucket listing.
    assert [call.args[0] for call in log.calls if call.name == "objects.delete_prefix"] == [
        "voice-designs/d-1/",
        "generation-jobs/j-1/",
        "generation-jobs/j-2/",
    ]
    assert result["deleted"] == {
        "voice_id": VOICE_ID,
        "name": "1-ai",
        "published_version": 3,
        "design_ids": ["d-1"],
        "job_ids": ["j-1", "j-2"],
    }
    assert result["published_openings"] == 2
    assert result["objects"] == {
        "prefixes": ["voice-designs/d-1/", "generation-jobs/j-1/", "generation-jobs/j-2/"],
        "listed": 3,
        "failed": [],
    }
    # Fish is opt-in: nothing was even looked up.
    assert result["fish"] is None
    assert not log.called("ledger.unreferenced_models")
    assert not log.called("fish.delete_voice_model")


async def test_delete_of_a_never_published_voice_skips_the_product_api() -> None:
    log = CallLog()
    never = {**REMOVED, "voice": NEVER_PUBLISHED_VOICE}
    service = publisher(
        log,
        ledger=ledger_stub(log, prepare_deletion=NEVER_PUBLISHED_VOICE, delete_voice=never),
        delete={},
    )
    result = await service.delete(VOICE_ID)

    assert not log.called("voice_svc.delete")
    assert log.called("ledger.delete_voice")
    assert result["deleted"]["published_version"] is None
    assert result["published_openings"] == 0


async def test_a_product_404_means_already_gone_and_the_ledger_is_still_deleted() -> None:
    """A previous run that died between the product DELETE and the ledger delete left the
    ledger row behind; re-running must finish the job instead of stopping at the 404."""

    log = CallLog()
    service = publisher(log, delete=upstream_error(404, "voice not found"))
    result = await service.delete(VOICE_ID)

    assert log.called("ledger.delete_voice")
    assert result["published_openings"] == 0


@pytest.mark.parametrize("status", [409, 500, None])
async def test_any_other_product_failure_is_502_before_the_ledger_is_touched(
    status: int | None,
) -> None:
    log = CallLog()
    service = publisher(log, delete=upstream_error(status, "voice is active"))
    with pytest.raises(PublishError) as raised:
        await service.delete(VOICE_ID)

    assert raised.value.status == 502
    assert raised.value.upstream_status == status
    assert raised.value.message.startswith("제품 API delete 실패:")
    if status is not None:
        # The product's own sentence (e.g. a 409 "still active" drift) reaches the operator.
        assert "voice is active" in raised.value.message
    assert not log.called("ledger.delete_voice")
    assert not log.called("objects.delete_prefix")


async def test_delete_preflight_and_guard_stop_before_any_deletion() -> None:
    log = CallLog()
    blocked = publisher(
        log,
        ledger=ledger_stub(log, prepare_deletion=ApiError(409, "voice must be retired")),
        delete={},
    )
    with pytest.raises(ApiError, match="must be retired"):
        await blocked.delete(VOICE_ID)
    assert log.names == ["ledger.with_publication_lock", "ledger.prepare_deletion"]

    log = CallLog()
    in_use = publisher(
        log,
        api_svc=Stub(log, "api_svc", voice_characters=[VoiceCharacter(id=7, name="루나")]),
        delete={},
    )
    with pytest.raises(VoiceInUseError):
        await in_use.delete(VOICE_ID)
    assert not log.called("voice_svc.delete")
    assert not log.called("ledger.delete_voice")


async def test_purge_remote_without_a_fish_key_is_503_before_anything_is_deleted() -> None:
    from app.clients.fish import MISSING_KEY_PURGE

    log = CallLog()
    service = publisher(log, fish_api_key=None, delete={})
    with pytest.raises(ApiError) as raised:
        await service.delete(VOICE_ID, purge_remote=True)

    assert (raised.value.status, raised.value.message) == (503, MISSING_KEY_PURGE)
    assert log.names == []

    # Without the flag the missing key does not matter.
    await service.delete(VOICE_ID)
    assert log.called("ledger.delete_voice")


async def test_purge_remote_deletes_only_the_models_no_surviving_row_references() -> None:
    log = CallLog()
    service = publisher(log, delete={})
    result = await service.delete(VOICE_ID, purge_remote=True)

    # The survivor check runs after the ledger transaction, on the unlocked ledger, with every
    # reference the deleted rows held.
    assert log.names.index("ledger.unreferenced_models") > log.names.index("ledger.delete_voice")
    assert log.args("ledger.unreferenced_models") == (["fish-base", "fish-happy", "fish-shared"],)
    fish_calls = [call for call in log.calls if call.name == "fish.delete_voice_model"]
    assert [call.kwargs for call in fish_calls] == [
        {"api_key": "fish-key", "reference_id": "fish-base"},
        {"api_key": "fish-key", "reference_id": "fish-happy"},
    ]
    assert result["fish"] == {
        "targets": ["fish-base", "fish-happy"],
        "removed": ["fish-base", "fish-happy"],
        "failed": [],
    }


async def test_object_and_fish_failures_are_reported_but_never_fail_the_delete() -> None:
    log = CallLog()
    calls = {"n": 0}

    async def flaky_prefix(prefix: str) -> dict[str, Any]:
        calls["n"] += 1
        if prefix.startswith("generation-jobs/j-1/"):
            raise RuntimeError("S3 down")
        return {"listed": 2, "failed": ["generation-jobs/j-2/x.wav"] if "j-2" in prefix else []}

    async def flaky_model(*, api_key: str, reference_id: str) -> None:
        if reference_id == "fish-happy":
            raise RuntimeError("Fish 500")

    service = publisher(
        log,
        objects=Stub(log, "objects", delete_prefix=flaky_prefix),
        delete_model=flaky_model,
        delete={},
    )
    result = await service.delete(VOICE_ID, purge_remote=True)

    assert result["objects"] == {
        "prefixes": ["voice-designs/d-1/", "generation-jobs/j-1/", "generation-jobs/j-2/"],
        "listed": 4,
        "failed": ["generation-jobs/j-1/", "generation-jobs/j-2/x.wav"],
    }
    assert result["fish"] == {
        "targets": ["fish-base", "fish-happy"],
        "removed": ["fish-base"],
        "failed": ["fish-happy"],
    }


async def test_without_an_object_store_every_prefix_is_reported_as_failed() -> None:
    log = CallLog()
    service = publisher(log, objects=None, delete={})
    result = await service.delete(VOICE_ID)
    assert result["objects"]["failed"] == result["objects"]["prefixes"]
    assert result["objects"]["listed"] == 0


# ── human-readable labels ────────────────────────────────────────────────────

BASELINE_ROW = {"id": "b-1", "voice_id": VOICE_ID, "provider_reference_id": "fish-base"}


def label_voice(status: str) -> dict[str, Any]:
    return {"id": VOICE_ID, "publication_status": status, "display_name": "맑은 여성",
            "description": "맑은 음색"}


async def test_labels_of_a_published_voice_are_patched_in_the_product_without_a_version() -> None:
    log = CallLog()
    ledger = ledger_stub(log, update_voice_labels=label_voice("active"))
    service = publisher(log, ledger=ledger, update_labels={"id": VOICE_ID})
    result = await service.update_labels(VOICE_ID, {"display_name": "맑은 여성"})
    assert result["product"] == "updated"
    assert log.names == ["ledger.update_voice_labels", "voice_svc.update_labels"]
    assert log.args("voice_svc.update_labels") == (
        VOICE_ID, {"display_name": "맑은 여성", "description": "맑은 음색"}
    )


async def test_labels_of_an_unpublished_voice_stay_in_the_ledger() -> None:
    log = CallLog()
    ledger = ledger_stub(log, update_voice_labels=label_voice("created"))
    result = await publisher(log, ledger=ledger).update_labels(VOICE_ID, {})
    assert result["product"] == "not_published"
    assert not log.called("voice_svc.update_labels")


async def test_a_product_failure_on_labels_is_502_after_the_ledger_changed() -> None:
    log = CallLog()
    ledger = ledger_stub(log, update_voice_labels=label_voice("inactive"))
    service = publisher(log, ledger=ledger, update_labels=upstream_error(None))
    with pytest.raises(PublishError) as raised:
        await service.update_labels(VOICE_ID, {})
    assert raised.value.status == 502 and "다시 저장" in raised.value.message
    assert log.called("ledger.update_voice_labels")


async def test_provider_labels_are_read_from_fish_trimmed_and_kept_on_the_baseline() -> None:
    log = CallLog()
    ledger = ledger_stub(
        log, get_baseline=BASELINE_ROW,
        set_baseline_provider_labels=lambda _v, _b, labels: {**BASELINE_ROW, **labels},
    )
    read = Stub(log, "fish", get_voice_model={"title": " ko-F-1 ", "description": "가" * 2100})
    service = VoicePublisher(ledger, Stub(log, "voice_svc"), fish_api_key="k",
                             read_model=read.get_voice_model)
    result = await service.refresh_provider_labels(VOICE_ID, "b-1")
    assert result["baseline"]["provider_title"] == "ko-F-1"
    assert len(result["baseline"]["provider_description"]) == 2000
    assert log.calls[1].kwargs == {"api_key": "k", "reference_id": "fish-base"}


async def test_provider_labels_need_a_key_and_report_a_fish_failure() -> None:
    log = CallLog()
    ledger = ledger_stub(log, get_baseline=BASELINE_ROW)
    no_key = VoicePublisher(ledger, Stub(log, "voice_svc"), fish_api_key=None)
    with pytest.raises(ApiError) as missing:
        await no_key.refresh_provider_labels(VOICE_ID, "b-1")
    assert missing.value.status == 503
    denied = Stub(log, "fish", get_voice_model=RuntimeError("403 Permission denied"))
    failing = VoicePublisher(ledger, Stub(log, "voice_svc"), fish_api_key="k",
                             read_model=denied.get_voice_model)
    with pytest.raises(ApiError) as failed:
        await failing.refresh_provider_labels(VOICE_ID, "b-1")
    assert failed.value.status == 502
    assert not log.called("ledger.set_baseline_provider_labels")

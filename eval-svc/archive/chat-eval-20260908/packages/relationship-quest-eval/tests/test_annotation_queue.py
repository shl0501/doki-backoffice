from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_eval.annotation_queue import (
    TRANSCRIPT_REVIEW_SCORE_CONFIGS,
    AnnotationQueueError,
    ReviewItem,
    TranscriptReviewQueue,
    review_items_from_run_directories,
)
from relationship_quest_eval.score_catalog import LangfuseScoreConfigCatalog


class FakeAnnotationQueues:
    def __init__(self) -> None:
        self.queues: list[SimpleNamespace] = []
        self.items: dict[str, list[SimpleNamespace]] = {}
        self.create_queue_calls: list[dict] = []
        self.create_item_calls: list[dict] = []

    def list_queues(self, *, page: int, limit: int):
        return SimpleNamespace(data=self._page(self.queues, page, limit))

    def create_queue(self, *, name: str, score_config_ids, description: str):
        self.create_queue_calls.append(
            {
                "name": name,
                "score_config_ids": list(score_config_ids),
                "description": description,
            }
        )
        queue = SimpleNamespace(id=f"queue-{len(self.queues) + 1}", name=name)
        self.queues.append(queue)
        self.items[queue.id] = []
        return queue

    def list_queue_items(self, queue_id: str, *, page: int, limit: int):
        return SimpleNamespace(data=self._page(self.items.get(queue_id, []), page, limit))

    def create_queue_item(self, queue_id: str, *, object_id: str, object_type: str):
        self.create_item_calls.append(
            {"queue_id": queue_id, "object_id": object_id, "object_type": object_type}
        )
        item = SimpleNamespace(id=f"item-{len(self.create_item_calls)}", object_id=object_id)
        self.items.setdefault(queue_id, []).append(item)
        return item

    @staticmethod
    def _page(values, page: int, limit: int):
        start = (page - 1) * limit
        return values[start : start + limit]


class FakeScoreConfigs:
    def __init__(self) -> None:
        self.values: list[SimpleNamespace] = []

    def get(self, *, limit: int):
        return SimpleNamespace(data=self.values)

    def create(self, **kwargs):
        value = SimpleNamespace(
            id=f"config-{len(self.values) + 1}", is_archived=False, **kwargs
        )
        self.values.append(value)
        return value


class FakeClient:
    def __init__(self) -> None:
        self.annotation_queues = FakeAnnotationQueues()
        self.score_configs = FakeScoreConfigs()
        self.api = SimpleNamespace(
            annotation_queues=self.annotation_queues,
            score_configs=self.score_configs,
        )


def _synced_config_ids(client: FakeClient) -> dict[str, str]:
    return dict(LangfuseScoreConfigCatalog(client).sync().config_ids)


def test_ensure_creates_the_queue_with_the_triage_rubric_attached() -> None:
    client = FakeClient()
    config_ids = _synced_config_ids(client)

    result = TranscriptReviewQueue(client).ensure(score_config_ids=config_ids)

    assert result.status == "CREATED"
    assert result.score_config_names == TRANSCRIPT_REVIEW_SCORE_CONFIGS
    created = client.annotation_queues.create_queue_calls[0]
    # The rubric is attached in review order, so the queue presents the three
    # transcript-only dimensions before the one needing the engine verdict.
    assert created["score_config_ids"] == [
        config_ids[name] for name in TRANSCRIPT_REVIEW_SCORE_CONFIGS
    ]
    assert "3=" in created["description"] or "3=ship" in created["description"]


def test_ensure_is_idempotent() -> None:
    client = FakeClient()
    config_ids = _synced_config_ids(client)
    queue = TranscriptReviewQueue(client)

    first = queue.ensure(score_config_ids=config_ids)
    second = queue.ensure(score_config_ids=config_ids)

    assert first.status == "CREATED"
    assert second.status == "UNCHANGED"
    assert second.queue_id == first.queue_id
    assert len(client.annotation_queues.create_queue_calls) == 1


def test_ensure_refuses_when_score_configs_are_not_synced() -> None:
    client = FakeClient()

    with pytest.raises(AnnotationQueueError) as error:
        TranscriptReviewQueue(client).ensure(score_config_ids={})

    assert TRANSCRIPT_REVIEW_SCORE_CONFIGS[0] in str(error.value)


def test_enqueue_skips_traces_that_are_already_queued() -> None:
    client = FakeClient()
    queue = TranscriptReviewQueue(client)
    ensured = queue.ensure(score_config_ids=_synced_config_ids(client))
    items = (
        ReviewItem(scenario_id="pass_01", run_id="run-1", trace_id="trace-a"),
        ReviewItem(scenario_id="hold_07", run_id="run-2", trace_id="trace-b"),
    )

    first = queue.enqueue(queue_id=ensured.queue_id, items=items, object_type="TRACE")
    # Re-pushing the same sweep must not hand the reviewer duplicate work.
    second = queue.enqueue(queue_id=ensured.queue_id, items=items, object_type="TRACE")

    assert [item.trace_id for item in first.enqueued] == ["trace-a", "trace-b"]
    assert first.skipped == ()
    assert second.enqueued == ()
    assert [item.trace_id for item in second.skipped] == ["trace-a", "trace-b"]
    assert len(client.annotation_queues.create_item_calls) == 2


def test_enqueue_deduplicates_within_a_single_batch() -> None:
    client = FakeClient()
    queue = TranscriptReviewQueue(client)
    ensured = queue.ensure(score_config_ids=_synced_config_ids(client))
    repeated = ReviewItem(scenario_id="pass_01", run_id="run-1", trace_id="trace-a")

    result = queue.enqueue(queue_id=ensured.queue_id, items=(repeated, repeated))

    assert len(result.enqueued) == 1
    assert len(result.skipped) == 1
    assert len(client.annotation_queues.create_item_calls) == 1


def test_session_reviews_queue_the_run_and_trace_reviews_queue_the_trace() -> None:
    client = FakeClient()
    queue = TranscriptReviewQueue(client)
    ensured = queue.ensure(score_config_ids=_synced_config_ids(client))
    item = ReviewItem(scenario_id="pass_01", run_id="run-1", trace_id="trace-a")

    # A transcript review needs every turn, and only the session holds them; the
    # settlement trace carries the whole conversation only for runs recorded after
    # `_review_transcript` was added.
    queue.enqueue(queue_id=ensured.queue_id, items=(item,), object_type="SESSION")
    queue.enqueue(queue_id=ensured.queue_id, items=(item,), object_type="TRACE")

    assert [
        (call["object_type"], call["object_id"])
        for call in client.annotation_queues.create_item_calls
    ] == [("SESSION", "run-1"), ("TRACE", "trace-a")]


def test_enqueue_rejects_an_unsupported_object_type() -> None:
    client = FakeClient()
    queue = TranscriptReviewQueue(client)
    ensured = queue.ensure(score_config_ids=_synced_config_ids(client))

    with pytest.raises(AnnotationQueueError):
        queue.enqueue(queue_id=ensured.queue_id, items=(), object_type="DATASET")


def _write_summary(directory: Path, payload: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    return directory


def test_review_items_read_the_terminal_trace_from_run_artifacts(tmp_path: Path) -> None:
    run = _write_summary(
        tmp_path / "run-1",
        {
            "runId": "split-live-001",
            "scenarioId": "split_arranged_early_proposal_fail_07",
            "traceIds": ["trace-1", "trace-2"],
            "terminalTraceId": "trace-2",
        },
    )

    items = review_items_from_run_directories([run])

    assert items == (
        ReviewItem(
            scenario_id="split_arranged_early_proposal_fail_07",
            run_id="split-live-001",
            trace_id="trace-2",
        ),
    )


def test_review_items_fall_back_to_the_last_trace_for_older_runs(tmp_path: Path) -> None:
    # Runs recorded before `terminalTraceId` existed still carry an ordered trace list.
    run = _write_summary(
        tmp_path / "run-1",
        {"runId": "old-run", "scenarioId": "pass_01", "traceIds": ["a", "b", "c"]},
    )

    items = review_items_from_run_directories([run])

    assert items[0].trace_id == "c"


def test_review_items_reject_a_run_without_artifacts(tmp_path: Path) -> None:
    with pytest.raises(AnnotationQueueError) as error:
        review_items_from_run_directories([tmp_path / "missing"])

    assert "summary.json" in str(error.value)

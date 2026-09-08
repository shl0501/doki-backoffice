from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_eval.score_catalog import HUMAN_TRIAGE_CONFIGS

TRANSCRIPT_REVIEW_QUEUE_NAME = "split-transcript-review"
TRANSCRIPT_REVIEW_QUEUE_DESCRIPTION = (
    "Split runtime transcript review. Score each terminal trace on the 1~3 triage "
    "rubric: 3=ship as is, 2=noticeable but not disqualifying, 1=record as a "
    "regression. Point anchors are in each score config description."
)

# The 1~3 rubric, in the order reviewers should work through it: the three
# transcript-only dimensions first, then the one that needs the engine verdict.
TRANSCRIPT_REVIEW_SCORE_CONFIGS = tuple(name for name, _ in HUMAN_TRIAGE_CONFIGS)

# Human transcript review attaches to the session, which is the only object that holds
# every turn of a run. The terminal trace carries a transcript field, but only for runs
# recorded after that was added, and a reviewer still wants to open individual turns.
# Phase C's offline judge reads the terminal trace instead (that is what a dataset run
# item links); both see the same conversation, so their scores stay comparable.
DEFAULT_OBJECT_TYPE = "SESSION"
_SUPPORTED_OBJECT_TYPES = ("TRACE", "OBSERVATION", "SESSION")

_PAGE_LIMIT = 100


class AnnotationQueueError(RuntimeError):
    """Raised when the remote annotation queue cannot be reconciled."""


@dataclass(frozen=True, slots=True)
class ReviewItem:
    scenario_id: str
    run_id: str
    trace_id: str

    def __post_init__(self) -> None:
        if not self.scenario_id.strip():
            raise ValueError("review item scenario_id must not be empty")
        if not self.run_id.strip():
            raise ValueError("review item run_id must not be empty")
        if not self.trace_id.strip():
            raise ValueError("review item trace_id must not be empty")

    def object_id_for(self, object_type: str) -> str:
        """The id to queue for this object type.

        A run's session id is its run id, and the session is what holds every turn.
        Trace and observation reviews address the settlement trace instead.
        """
        return self.run_id if object_type == "SESSION" else self.trace_id


@dataclass(frozen=True, slots=True)
class AnnotationQueueEnsureResult:
    queue_id: str
    status: str
    queue_name: str
    score_config_names: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "queueId": self.queue_id,
            "status": self.status,
            "queueName": self.queue_name,
            "scoreConfigNames": list(self.score_config_names),
        }


@dataclass(frozen=True, slots=True)
class AnnotationQueueEnqueueResult:
    queue_id: str
    object_type: str
    enqueued: tuple[ReviewItem, ...]
    skipped: tuple[ReviewItem, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "queueId": self.queue_id,
            "objectType": self.object_type,
            "enqueued": [
                {
                    "scenarioId": item.scenario_id,
                    "runId": item.run_id,
                    "objectId": item.object_id_for(self.object_type),
                }
                for item in self.enqueued
            ],
            "skipped": [
                {
                    "scenarioId": item.scenario_id,
                    "runId": item.run_id,
                    "objectId": item.object_id_for(self.object_type),
                }
                for item in self.skipped
            ],
        }


class TranscriptReviewQueue:
    """Reconciles the human transcript-review queue and enqueues finished runs.

    Both operations are idempotent, matching how the dataset and score-config
    gateways behave: a second sweep of the same runs must not duplicate work for
    the reviewer, and re-running the command after a partial failure must resume
    rather than start over.
    """

    def __init__(
        self,
        client: Any,
        *,
        queue_name: str = TRANSCRIPT_REVIEW_QUEUE_NAME,
    ) -> None:
        self._client = client
        self._queue_name = queue_name

    def ensure(
        self, *, score_config_ids: Mapping[str, str]
    ) -> AnnotationQueueEnsureResult:
        missing = tuple(
            name
            for name in TRANSCRIPT_REVIEW_SCORE_CONFIGS
            if name not in score_config_ids
        )
        if missing:
            raise AnnotationQueueError(
                "score configs are not synced yet: " + ", ".join(missing)
            )
        existing = self._find_queue()
        if existing is not None:
            return AnnotationQueueEnsureResult(
                queue_id=existing.id,
                status="UNCHANGED",
                queue_name=self._queue_name,
                score_config_names=TRANSCRIPT_REVIEW_SCORE_CONFIGS,
            )
        created = self._client.api.annotation_queues.create_queue(
            name=self._queue_name,
            score_config_ids=[
                score_config_ids[name] for name in TRANSCRIPT_REVIEW_SCORE_CONFIGS
            ],
            description=TRANSCRIPT_REVIEW_QUEUE_DESCRIPTION,
        )
        return AnnotationQueueEnsureResult(
            queue_id=created.id,
            status="CREATED",
            queue_name=self._queue_name,
            score_config_names=TRANSCRIPT_REVIEW_SCORE_CONFIGS,
        )

    def enqueue(
        self,
        *,
        queue_id: str,
        items: Sequence[ReviewItem],
        object_type: str = DEFAULT_OBJECT_TYPE,
    ) -> AnnotationQueueEnqueueResult:
        if object_type not in _SUPPORTED_OBJECT_TYPES:
            raise AnnotationQueueError(f"unsupported queue object type: {object_type}")
        present = self._existing_object_ids(queue_id)
        enqueued: list[ReviewItem] = []
        skipped: list[ReviewItem] = []
        seen: set[str] = set()
        for item in items:
            object_id = item.object_id_for(object_type)
            if object_id in present or object_id in seen:
                skipped.append(item)
                continue
            self._client.api.annotation_queues.create_queue_item(
                queue_id,
                object_id=object_id,
                object_type=object_type,
            )
            seen.add(object_id)
            enqueued.append(item)
        return AnnotationQueueEnqueueResult(
            queue_id=queue_id,
            object_type=object_type,
            enqueued=tuple(enqueued),
            skipped=tuple(skipped),
        )

    def _find_queue(self) -> Any | None:
        for queue in self._paginate(self._client.api.annotation_queues.list_queues):
            if queue.name == self._queue_name:
                return queue
        return None

    def _existing_object_ids(self, queue_id: str) -> frozenset[str]:
        def _list(**kwargs: Any) -> Any:
            return self._client.api.annotation_queues.list_queue_items(
                queue_id, **kwargs
            )

        return frozenset(item.object_id for item in self._paginate(_list))

    @staticmethod
    def _paginate(list_call: Any) -> list[Any]:
        collected: list[Any] = []
        page = 1
        while True:
            response = list_call(page=page, limit=_PAGE_LIMIT)
            batch = list(getattr(response, "data", ()) or ())
            collected.extend(batch)
            if len(batch) < _PAGE_LIMIT:
                return collected
            page += 1


def review_items_from_run_directories(
    directories: Iterable[Path],
) -> tuple[ReviewItem, ...]:
    """Read the terminal trace of each finished live run from its artifacts.

    The queue is filled from run artifacts rather than during the run itself so a
    sweep that already cost provider calls is never re-executed just to be reviewed,
    and so an interrupted push can simply be repeated.
    """
    items: list[ReviewItem] = []
    for directory in directories:
        summary_path = Path(directory) / "summary.json"
        if not summary_path.is_file():
            raise AnnotationQueueError(f"run summary not found: {summary_path}")
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        object_id = summary.get("terminalTraceId")
        if not object_id:
            # Runs recorded before `terminalTraceId` was written still carry an
            # ordered trace list whose last entry is the settlement trace.
            trace_ids = summary.get("traceIds") or ()
            object_id = trace_ids[-1] if trace_ids else None
        if not object_id:
            raise AnnotationQueueError(f"run summary has no trace to review: {summary_path}")
        items.append(
            ReviewItem(
                scenario_id=str(summary.get("scenarioId", "")),
                run_id=str(summary.get("runId", "")),
                trace_id=str(object_id),
            )
        )
    return tuple(items)


__all__ = [
    "DEFAULT_OBJECT_TYPE",
    "TRANSCRIPT_REVIEW_QUEUE_NAME",
    "TRANSCRIPT_REVIEW_SCORE_CONFIGS",
    "AnnotationQueueEnqueueResult",
    "AnnotationQueueEnsureResult",
    "AnnotationQueueError",
    "ReviewItem",
    "TranscriptReviewQueue",
    "review_items_from_run_directories",
]

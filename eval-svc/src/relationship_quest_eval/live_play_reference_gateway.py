"""Preserved live-play run dumps -> a Langfuse REFERENCE dataset (never Golden).

`docs/evaluations/poc-first-live-play-20260810/run_*.json` is a small, curated set of
whole-run dumps from the first offline three-chapter live play. Unlike every other
dataset gateway in this package (`split_langfuse_gateway.py`, `r5_langfuse_gateway.py`,
`chapter_draft.py`), these dumps carry no per-turn assessor judgment — there is no
`expected_output` to mirror, and this set must never be read as a regression gate.
Items exist so a human (or, later, a judge) can look at real turns with real settlement
outcomes attached as observational metadata only.

Mirrors the existing "pure local mirror -> thin network gateway" split used by
`r5_langfuse_gateway.build_journey_dataset_mirror` / `R5JourneyDatasetGateway`:
nothing in this module resolves credentials or performs network I/O except
`LangfuseLivePlayReferenceGateway.sync`, so a CLI dry run can call
`build_reference_mirror` + `build_reference_dry_run_plan` with zero network I/O and no
dotenv load, and `--execute` is the only path that touches a client.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SOURCE_DIR = Path("docs/evaluations/poc-first-live-play-20260810")
DEFAULT_DATASET_NAME = "ref-live-play-20260810-dev"
DEFAULT_PERSONA_REVISION = "han-seoyun-musical-r5"
DEFAULT_CAPTURED_AT = "2026-08-10"

RUN_DUMP_GLOB = "run_*.json"
_SAMPLE_ITEM_ID_LIMIT = 5
_MESSAGE_ROLES = frozenset({"user", "character"})

LIVE_PLAY_REFERENCE_DESCRIPTION_KO = (
    "자유 플레이 참고 셋 — Golden 아님, 회귀 게이트 금지, expectation 없음"
)


class LivePlayReferenceError(ValueError):
    """Raised when live-play reference dataset inputs, names, or remote state are invalid."""


@dataclass(frozen=True, slots=True)
class LivePlayReferenceItem:
    item_id: str
    input: dict[str, Any]
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RunMappingResult:
    run_id: str
    source_path: Path
    item_ids: tuple[str, ...]
    skipped_turns: tuple[int, ...]

    @property
    def item_count(self) -> int:
        return len(self.item_ids)


@dataclass(frozen=True, slots=True)
class LivePlayReferenceMirror:
    dataset_name: str
    description: str
    metadata: dict[str, Any]
    items: tuple[LivePlayReferenceItem, ...]
    run_results: tuple[RunMappingResult, ...]

    @property
    def total_item_count(self) -> int:
        return len(self.items)

    @property
    def total_skipped_count(self) -> int:
        return sum(len(result.skipped_turns) for result in self.run_results)


@dataclass(frozen=True, slots=True)
class LivePlayReferenceSyncResult:
    status: str
    dataset_name: str
    dataset_id: str
    item_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            "syncStatus": self.status,
            "datasetName": self.dataset_name,
            "datasetId": self.dataset_id,
            "itemCount": self.item_count,
        }


# ---------------------------------------------------------------------------
# Name guard — a reference set must never masquerade as a Golden dataset.
# ---------------------------------------------------------------------------


def validate_reference_dataset_name(name: str) -> str:
    text = name.strip() if isinstance(name, str) else ""
    if not text:
        raise LivePlayReferenceError("reference dataset name must be non-empty text")
    if "golden" in text.lower():
        raise LivePlayReferenceError(
            "reference dataset name must not contain 'golden' — this set is a "
            f"free-play REFERENCE mirror, never a Golden dataset: {name!r}"
        )
    return text


# ---------------------------------------------------------------------------
# Local file discovery — only `source_dir`/run_*.json, never subdirectories or
# other files. `Path.glob` (non-recursive) already enforces this; the
# dedicated function exists so the rule has one obvious call site to audit.
# ---------------------------------------------------------------------------


def discover_run_dump_paths(source_dir: Path) -> list[Path]:
    return sorted(Path(source_dir).glob(RUN_DUMP_GLOB))


# ---------------------------------------------------------------------------
# Pure per-run mapping: one dataset item per completed user<->character turn
# pair. No file or network I/O — takes an already-parsed dump.
# ---------------------------------------------------------------------------


def map_run_to_items(
    dump: Mapping[str, Any],
    *,
    persona_revision: str = DEFAULT_PERSONA_REVISION,
    captured_at: str = DEFAULT_CAPTURED_AT,
) -> tuple[list[LivePlayReferenceItem], list[int]]:
    run_id = dump.get("runId")
    if not isinstance(run_id, str) or not run_id.strip():
        raise LivePlayReferenceError("run dump is missing a non-empty 'runId'")
    chapter_id = dump.get("chapterId")

    messages = dump.get("messages")
    if not isinstance(messages, list):
        raise LivePlayReferenceError(f"run dump {run_id!r} is missing a 'messages' list")

    ordered_messages: list[dict[str, Any]] = []
    turns: dict[int, dict[str, str]] = {}
    for message in messages:
        if not isinstance(message, Mapping):
            raise LivePlayReferenceError(
                f"run dump {run_id!r} has a malformed message: {message!r}"
            )
        turn_no = message.get("turnNo")
        role = message.get("role")
        text = message.get("text")
        if not isinstance(turn_no, int) or role not in _MESSAGE_ROLES or not isinstance(text, str):
            raise LivePlayReferenceError(
                f"run dump {run_id!r} has a malformed message: {message!r}"
            )
        ordered_messages.append({"turnNo": turn_no, "role": role, "text": text})
        turns.setdefault(turn_no, {})[role] = text

    item_metadata = _run_metadata(
        dump, persona_revision=persona_revision, captured_at=captured_at
    )

    items: list[LivePlayReferenceItem] = []
    skipped: list[int] = []
    for turn_no in sorted(turns):
        bucket = turns[turn_no]
        user_text = bucket.get("user")
        character_text = bucket.get("character")
        if user_text is None or character_text is None:
            skipped.append(turn_no)
            continue
        history = [
            {"role": message["role"], "text": message["text"]}
            for message in ordered_messages
            if message["turnNo"] < turn_no
        ]
        items.append(
            LivePlayReferenceItem(
                item_id=f"{run_id}-t{turn_no:02d}",
                input={
                    "chapterId": chapter_id,
                    "runId": run_id,
                    "turnNo": turn_no,
                    "history": history,
                    "userMessage": user_text,
                    "characterDialogue": character_text,
                },
                metadata=item_metadata,
            )
        )
    return items, skipped


def _run_metadata(
    dump: Mapping[str, Any],
    *,
    persona_revision: str,
    captured_at: str,
) -> dict[str, Any]:
    settlement = dump.get("settlement")
    settlement = settlement if isinstance(settlement, Mapping) else {}
    evaluation = dump.get("evaluation")
    evaluation = evaluation if isinstance(evaluation, Mapping) else {}
    metrics = settlement.get("metrics")
    metrics = metrics if isinstance(metrics, Mapping) else {}
    relationship = dump.get("relationship")
    relationship = relationship if isinstance(relationship, Mapping) else {}

    settlement_outcome = settlement.get("outcome")
    source_run_outcome = (
        settlement_outcome if settlement_outcome is not None else evaluation.get("outcome")
    )
    reason_codes = settlement.get("reasonCodes")
    distinct_positive_reasons = metrics.get("distinctPositiveReasons")
    axes = relationship.get("axes")
    deltas = relationship.get("deltas")

    return {
        "referenceOnly": True,
        "sourceRunOutcome": source_run_outcome,
        "settlementReasonCodes": list(reason_codes) if reason_codes else [],
        "positiveMeaningfulTurns": metrics.get("positiveMeaningfulTurns"),
        "distinctPositiveReasons": (
            list(distinct_positive_reasons) if distinct_positive_reasons else []
        ),
        "finalAxes": dict(axes) if isinstance(axes, Mapping) else {},
        "axesDeltas": dict(deltas) if isinstance(deltas, Mapping) else {},
        "personaRevision": persona_revision,
        "capturedAt": captured_at,
    }


# ---------------------------------------------------------------------------
# Mirror assembly — local file I/O only (reads `source_dir`/run_*.json), no
# network. This is what a future CLI dry run calls directly.
# ---------------------------------------------------------------------------


def build_reference_mirror(
    source_dir: Path,
    dataset_name: str,
    *,
    persona_revision: str = DEFAULT_PERSONA_REVISION,
    captured_at: str = DEFAULT_CAPTURED_AT,
) -> LivePlayReferenceMirror:
    name = validate_reference_dataset_name(dataset_name)
    resolved_source_dir = Path(source_dir)
    paths = discover_run_dump_paths(resolved_source_dir)
    if not paths:
        raise LivePlayReferenceError(
            f"no {RUN_DUMP_GLOB!r} files found under {resolved_source_dir}"
        )

    run_results: list[RunMappingResult] = []
    items: list[LivePlayReferenceItem] = []
    for path in paths:
        dump = _load_run_dump(path)
        run_items, skipped_turns = map_run_to_items(
            dump, persona_revision=persona_revision, captured_at=captured_at
        )
        # map_run_to_items already raised on a missing/empty runId, so by this
        # point dump["runId"] is a validated non-empty string.
        run_id = dump["runId"]
        run_results.append(
            RunMappingResult(
                run_id=run_id,
                source_path=path,
                item_ids=tuple(item.item_id for item in run_items),
                skipped_turns=tuple(skipped_turns),
            )
        )
        items.extend(run_items)

    if len({item.item_id for item in items}) != len(items):
        raise LivePlayReferenceError("live-play reference item ids collide across run dumps")

    total_items = len(items)
    total_skipped = sum(len(result.skipped_turns) for result in run_results)
    metadata: dict[str, Any] = {
        "kind": "REFERENCE",
        "status": "DRAFT",
        "golden": False,
        "sourceOfTruth": "repository",
        "sourceDirectory": str(resolved_source_dir),
        "runCount": len(run_results),
        "totalItemCount": total_items,
        "totalSkippedCount": total_skipped,
        "personaRevision": persona_revision,
        "capturedAt": captured_at,
    }
    return LivePlayReferenceMirror(
        dataset_name=name,
        description=_dataset_description(resolved_source_dir),
        metadata=metadata,
        items=tuple(items),
        run_results=tuple(run_results),
    )


def _load_run_dump(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _dataset_description(source_dir: Path) -> str:
    return f"{LIVE_PLAY_REFERENCE_DESCRIPTION_KO} (source: {source_dir})"


# ---------------------------------------------------------------------------
# Dry-run plan — pure formatting of an already-built mirror. No network I/O.
# ---------------------------------------------------------------------------


def build_reference_dry_run_plan(mirror: LivePlayReferenceMirror) -> dict[str, Any]:
    return {
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "remoteAccessAttempted": False,
        "datasetName": mirror.dataset_name,
        "totalItemCount": mirror.total_item_count,
        "totalSkippedCount": mirror.total_skipped_count,
        "runs": [
            {
                "runId": result.run_id,
                "itemCount": result.item_count,
                "skippedTurns": list(result.skipped_turns),
            }
            for result in mirror.run_results
        ],
        "sampleItemIds": [
            item.item_id for item in mirror.items[:_SAMPLE_ITEM_ID_LIMIT]
        ],
        "nextAction": "Add --execute after approving the reference dataset mirror.",
    }


# ---------------------------------------------------------------------------
# Gateway — the only part of this module that performs network I/O. Takes an
# already-constructed client, same as LangfuseSplitDatasetGateway /
# R5JourneyDatasetGateway; resolving credentials is the caller's job.
# ---------------------------------------------------------------------------


class LangfuseLivePlayReferenceGateway:
    """Read/create the live-play reference dataset mirror through an injected client."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def sync(self, mirror: LivePlayReferenceMirror) -> LivePlayReferenceSyncResult:
        validate_reference_dataset_name(mirror.dataset_name)
        expected_items = {item.item_id: item for item in mirror.items}
        try:
            dataset = self._client.get_dataset(mirror.dataset_name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise LivePlayReferenceError(
                    "failed to read the Langfuse live-play reference dataset"
                ) from error
        else:
            self._assert_remote_matches(dataset, mirror, expected_items)
            return LivePlayReferenceSyncResult(
                status="UNCHANGED",
                dataset_name=mirror.dataset_name,
                dataset_id=dataset.id,
                item_count=len(expected_items),
            )

        dataset = self._client.create_dataset(
            name=mirror.dataset_name,
            description=mirror.description,
            metadata=dict(mirror.metadata),
        )
        for item in mirror.items:
            self._client.create_dataset_item(
                dataset_name=mirror.dataset_name,
                id=item.item_id,
                input=item.input,
                expected_output=None,
                metadata=item.metadata,
            )
        self._client.flush()
        return LivePlayReferenceSyncResult(
            status="CREATED",
            dataset_name=mirror.dataset_name,
            dataset_id=dataset.id,
            item_count=len(expected_items),
        )

    def _assert_remote_matches(
        self,
        dataset: Any,
        mirror: LivePlayReferenceMirror,
        expected_items: dict[str, LivePlayReferenceItem],
    ) -> None:
        remote_metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
        if remote_metadata != dict(mirror.metadata):
            raise LivePlayReferenceError(
                "Langfuse live-play reference dataset metadata differs from the local "
                "mirror; use a new --dataset-name for a different capture"
            )
        active = _active_items(dataset)
        if set(active) != set(expected_items):
            raise LivePlayReferenceError(
                "Langfuse live-play reference dataset item set differs from the local mirror"
            )
        for item_id, item in expected_items.items():
            remote = active[item_id]
            if remote.input != item.input or remote.metadata != item.metadata:
                raise LivePlayReferenceError(
                    "Langfuse live-play reference dataset contains drift; use a new "
                    "--dataset-name for a different capture"
                )


def _active_items(dataset: Any) -> dict[str, Any]:
    return {
        item.id: item
        for item in getattr(dataset, "items", ())
        if getattr(getattr(item, "status", None), "value", "ACTIVE") == "ACTIVE"
    }


__all__ = [
    "DEFAULT_CAPTURED_AT",
    "DEFAULT_DATASET_NAME",
    "DEFAULT_PERSONA_REVISION",
    "DEFAULT_SOURCE_DIR",
    "LIVE_PLAY_REFERENCE_DESCRIPTION_KO",
    "RUN_DUMP_GLOB",
    "LangfuseLivePlayReferenceGateway",
    "LivePlayReferenceError",
    "LivePlayReferenceItem",
    "LivePlayReferenceMirror",
    "LivePlayReferenceSyncResult",
    "RunMappingResult",
    "build_reference_dry_run_plan",
    "build_reference_mirror",
    "discover_run_dump_paths",
    "map_run_to_items",
    "validate_reference_dataset_name",
]

"""`sync-langfuse-live-play-reference` support: local mapping + gateway sync.

This dataset is explicitly NOT a Golden dataset — preserved live-play run dumps have
no per-turn assessment recorded, so items carry no `expected_output` and must never
gate regressions. Coverage here matches the TDD list from the task brief: item mapping
(id format, history ordering, pairing, skip counting) from a realistic fixture, the
`golden` name guard, and dry-run plan shape with zero network I/O (gateway-construction
spy). The CLI subcommand itself is registered in a follow-up commit — see the skipped
test at the bottom — because `cli.py` is being edited concurrently by another agent on
this branch.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from relationship_quest_eval import live_play_reference_gateway as gw
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
REAL_SOURCE_DIR = PROJECT_ROOT / "docs" / "evaluations" / "poc-first-live-play-20260810"


# ---------------------------------------------------------------------------
# Fixture builder — a small synthetic run dump matching the verified shape:
# 3 complete user/character turn pairs + 1 trailing lone user message (no
# character reply), so skip-counting has something real to exercise.
# ---------------------------------------------------------------------------


def _sample_dump(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "runId": "run_test0001",
        "characterId": "han-seoyun",
        "chapterId": "FIRST_MEETING_CAFE",
        "chapter": {
            "status": "COMPLETED",
            "title": "카페 첫 만남",
            "goalSummary": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
            "entryStage": "STRANGER",
            "turnLimit": 15,
        },
        "turn": {"used": 3, "remaining": 12, "maximum": 15},
        "relationship": {
            "stage": "STRANGER",
            "axes": {"familiarity": 20, "trust": 10, "comfort": 12, "attraction": 5},
            "deltas": {"familiarity": 2, "trust": 1, "comfort": 0, "attraction": 1},
            "blockers": [],
        },
        "messages": [
            {"turnNo": 1, "role": "user", "text": "안녕하세요"},
            {"turnNo": 1, "role": "character", "text": "안녕하세요, 반가워요."},
            {"turnNo": 2, "role": "user", "text": "날씨가 좋네요"},
            {"turnNo": 2, "role": "character", "text": "그러게요, 산책하기 좋은 날이에요."},
            {"turnNo": 3, "role": "user", "text": "혹시 취미가 뭐예요?"},
            {"turnNo": 3, "role": "character", "text": "저는 뮤지컬 보는 걸 좋아해요."},
            {"turnNo": 4, "role": "user", "text": "다음에 또 봐요"},
        ],
        "evaluation": {
            "phase": "TERMINAL",
            "outcome": "FAIL",
            "completionAction": "RETRY_CHAPTER",
            "summary": "FAIL_NO_USER_PROPOSAL",
        },
        "settlement": {
            "outcome": "FAIL",
            "requiredCharacterAct": None,
            "reasonCodes": ["FAIL_NO_USER_PROPOSAL"],
            "targetStage": None,
            "nextChapterId": None,
            "metrics": {
                "positiveMeaningfulTurns": 2,
                "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY", "SHARED_INTEREST"],
                "prerequisiteSatisfied": False,
                "terminalBlockers": [],
            },
            "digest": "deadbeefcafe",
        },
        "unlockedChapterId": None,
        "debug": {
            "route": "NORMAL_CHAT",
            "assessedThroughTurn": 3,
            "pendingAssessmentTurns": [],
            "contractChapterId": "FIRST_MEETING_CAFE",
            "questSessionId": "quest-test-0001",
            "carryover": None,
        },
    }
    base.update(overrides)
    return base


def _write_dump(directory: Path, filename: str, dump: dict[str, Any]) -> Path:
    path = directory / filename
    path.write_text(json.dumps(dump, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Item mapping: id format, history ordering, pairing, skip counting.
# ---------------------------------------------------------------------------


def test_map_run_to_items_builds_ids_and_pairs_turns() -> None:
    items, skipped = gw.map_run_to_items(_sample_dump())

    assert [item.item_id for item in items] == [
        "run_test0001-t01",
        "run_test0001-t02",
        "run_test0001-t03",
    ]
    assert skipped == [4]


def test_map_run_to_items_input_shape_and_history_ordering() -> None:
    items, _skipped = gw.map_run_to_items(_sample_dump())

    first, second, third = items

    assert first.input == {
        "chapterId": "FIRST_MEETING_CAFE",
        "runId": "run_test0001",
        "turnNo": 1,
        "history": [],
        "userMessage": "안녕하세요",
        "characterDialogue": "안녕하세요, 반가워요.",
    }
    assert second.input["history"] == [
        {"role": "user", "text": "안녕하세요"},
        {"role": "character", "text": "안녕하세요, 반가워요."},
    ]
    assert second.input["userMessage"] == "날씨가 좋네요"
    assert second.input["characterDialogue"] == "그러게요, 산책하기 좋은 날이에요."

    assert third.input["history"] == [
        {"role": "user", "text": "안녕하세요"},
        {"role": "character", "text": "안녕하세요, 반가워요."},
        {"role": "user", "text": "날씨가 좋네요"},
        {"role": "character", "text": "그러게요, 산책하기 좋은 날이에요."},
    ]
    assert third.input["userMessage"] == "혹시 취미가 뭐예요?"
    assert third.input["characterDialogue"] == "저는 뮤지컬 보는 걸 좋아해요."


def test_map_run_to_items_skips_trailing_unpaired_user_message() -> None:
    # Turn 4 has a user message but no character reply — it must not become an
    # item, and it must still be visible as a skip for the dry-run plan.
    items, skipped = gw.map_run_to_items(_sample_dump())

    assert len(items) == 3
    assert skipped == [4]
    assert all(item.input["turnNo"] != 4 for item in items)


def test_map_run_to_items_skips_lone_character_message_too() -> None:
    dump = _sample_dump(
        messages=[
            {"turnNo": 1, "role": "user", "text": "안녕하세요"},
            {"turnNo": 1, "role": "character", "text": "안녕하세요, 반가워요."},
            # Turn 2 has only a character message — defensive edge case, not
            # observed in the real 9 dumps, but must not crash the mapper.
            {"turnNo": 2, "role": "character", "text": "어디 가세요?"},
        ]
    )

    items, skipped = gw.map_run_to_items(dump)

    assert len(items) == 1
    assert skipped == [2]


# ---------------------------------------------------------------------------
# Item mapping: metadata (run-level provenance, identical across a run's items).
# ---------------------------------------------------------------------------


def test_map_run_to_items_metadata_pulls_settlement_and_relationship_fields() -> None:
    items, _skipped = gw.map_run_to_items(_sample_dump())

    for item in items:
        assert item.metadata == {
            "referenceOnly": True,
            "sourceRunOutcome": "FAIL",
            "settlementReasonCodes": ["FAIL_NO_USER_PROPOSAL"],
            "positiveMeaningfulTurns": 2,
            "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY", "SHARED_INTEREST"],
            "finalAxes": {
                "familiarity": 20,
                "trust": 10,
                "comfort": 12,
                "attraction": 5,
            },
            "axesDeltas": {
                "familiarity": 2,
                "trust": 1,
                "comfort": 0,
                "attraction": 1,
            },
            "personaRevision": "han-seoyun-musical-r5",
            "capturedAt": "2026-08-10",
        }


def test_map_run_to_items_accepts_persona_revision_and_captured_at_overrides() -> None:
    items, _skipped = gw.map_run_to_items(
        _sample_dump(), persona_revision="han-seoyun-musical-r6", captured_at="2026-09-01"
    )

    assert items[0].metadata["personaRevision"] == "han-seoyun-musical-r6"
    assert items[0].metadata["capturedAt"] == "2026-09-01"


def test_map_run_to_items_falls_back_to_evaluation_outcome_when_settlement_missing() -> None:
    dump = _sample_dump()
    del dump["settlement"]
    dump["evaluation"] = {
        "phase": "TERMINAL",
        "outcome": "FAIL",
        "completionAction": "RETRY_CHAPTER",
        "summary": "FAIL_TERMINAL_BLOCKER",
    }

    items, _skipped = gw.map_run_to_items(dump)

    assert items[0].metadata["sourceRunOutcome"] == "FAIL"
    assert items[0].metadata["settlementReasonCodes"] == []
    assert items[0].metadata["positiveMeaningfulTurns"] is None
    assert items[0].metadata["distinctPositiveReasons"] == []


def test_map_run_to_items_prefers_settlement_outcome_over_evaluation_outcome() -> None:
    # Real dumps never disagree, but the task spec is explicit about which one
    # wins when both are present.
    dump = _sample_dump()
    dump["settlement"]["outcome"] = "PASS"
    dump["evaluation"]["outcome"] = "FAIL"

    items, _skipped = gw.map_run_to_items(dump)

    assert items[0].metadata["sourceRunOutcome"] == "PASS"


def test_map_run_to_items_rejects_malformed_message() -> None:
    dump = _sample_dump(
        messages=[{"turnNo": 1, "role": "narrator", "text": "..."}]
    )

    with pytest.raises(gw.LivePlayReferenceError):
        gw.map_run_to_items(dump)


def test_map_run_to_items_rejects_missing_run_id() -> None:
    dump = _sample_dump()
    del dump["runId"]

    with pytest.raises(gw.LivePlayReferenceError):
        gw.map_run_to_items(dump)


# ---------------------------------------------------------------------------
# Item mapping against the real preserved dumps (breadth check).
# ---------------------------------------------------------------------------


def test_map_run_to_items_against_real_pass_dump_has_no_skips() -> None:
    dump = json.loads((REAL_SOURCE_DIR / "run_93cb4fe96fa0.json").read_text(encoding="utf-8"))

    items, skipped = gw.map_run_to_items(dump)

    assert skipped == []
    assert len(items) == 12
    assert items[0].item_id == "run_93cb4fe96fa0-t01"
    assert items[-1].item_id == "run_93cb4fe96fa0-t12"
    assert items[0].metadata["sourceRunOutcome"] == "PASS"


# ---------------------------------------------------------------------------
# Dataset name guard: reference sets must never masquerade as Golden.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "golden-live-play-dev",
        "ref-live-play-golden-dev",
        "REF-GOLDEN-DEV",
        "Golden",
        "ref-Golden-play",
    ],
)
def test_validate_reference_dataset_name_rejects_golden_case_insensitively(name: str) -> None:
    with pytest.raises(gw.LivePlayReferenceError):
        gw.validate_reference_dataset_name(name)


@pytest.mark.parametrize("name", ["", "   "])
def test_validate_reference_dataset_name_rejects_empty(name: str) -> None:
    with pytest.raises(gw.LivePlayReferenceError):
        gw.validate_reference_dataset_name(name)


def test_validate_reference_dataset_name_accepts_default_name() -> None:
    assert gw.validate_reference_dataset_name(gw.DEFAULT_DATASET_NAME) == gw.DEFAULT_DATASET_NAME


def test_build_reference_mirror_rejects_dataset_name_containing_golden(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump())

    with pytest.raises(gw.LivePlayReferenceError):
        gw.build_reference_mirror(tmp_path, "totally-golden-dataset")


# ---------------------------------------------------------------------------
# File discovery: only `--source-dir`/run_*.json, never other directories.
# ---------------------------------------------------------------------------


def test_discover_run_dump_paths_only_matches_pattern_in_source_dir(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_1.json", _sample_dump(runId="run_1"))
    (tmp_path / "notes.md").write_text("not a run dump", encoding="utf-8")
    (tmp_path / "runx.json").write_text("{}", encoding="utf-8")
    subdir = tmp_path / "nested"
    subdir.mkdir()
    _write_dump(subdir, "run_2.json", _sample_dump(runId="run_2"))

    paths = gw.discover_run_dump_paths(tmp_path)

    assert paths == [tmp_path / "run_1.json"]


def test_discover_run_dump_paths_sorted_deterministically(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_b.json", _sample_dump(runId="run_b"))
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))

    paths = gw.discover_run_dump_paths(tmp_path)

    assert paths == [tmp_path / "run_a.json", tmp_path / "run_b.json"]


# ---------------------------------------------------------------------------
# Mirror assembly: dataset-level metadata/description, multi-run aggregation.
# ---------------------------------------------------------------------------


def test_build_reference_mirror_aggregates_runs_and_sets_dataset_metadata(
    tmp_path: Path,
) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))
    second = copy.deepcopy(_sample_dump(runId="run_b"))
    del second["messages"][-1]  # drop the trailing unpaired message: 3 items, 0 skips
    _write_dump(tmp_path, "run_b.json", second)

    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")

    assert mirror.dataset_name == "ref-test-dev"
    assert mirror.total_item_count == 6
    assert mirror.total_skipped_count == 1
    assert [result.run_id for result in mirror.run_results] == ["run_a", "run_b"]
    assert mirror.run_results[0].item_count == 3
    assert mirror.run_results[0].skipped_turns == (4,)
    assert mirror.run_results[1].item_count == 3
    assert mirror.run_results[1].skipped_turns == ()

    assert mirror.metadata["golden"] is False
    assert mirror.metadata["kind"] == "REFERENCE"
    assert mirror.metadata["status"] == "DRAFT"
    assert mirror.metadata["sourceDirectory"] == str(tmp_path)
    assert mirror.metadata["runCount"] == 2
    assert mirror.metadata["totalItemCount"] == 6
    assert mirror.metadata["totalSkippedCount"] == 1
    assert "Golden 아님" in mirror.description
    assert "회귀 게이트 금지" in mirror.description
    assert str(tmp_path) in mirror.description


def test_build_reference_mirror_raises_when_source_dir_has_no_run_dumps(
    tmp_path: Path,
) -> None:
    with pytest.raises(gw.LivePlayReferenceError):
        gw.build_reference_mirror(tmp_path, gw.DEFAULT_DATASET_NAME)


def test_build_reference_mirror_against_real_source_dir_defaults() -> None:
    mirror = gw.build_reference_mirror(REAL_SOURCE_DIR, gw.DEFAULT_DATASET_NAME)

    # 15+15+14+15+15+12+15+15+14 turns across the 9 preserved files, all fully
    # paired (verified against the raw dumps before writing this test).
    assert mirror.total_item_count == 130
    assert mirror.total_skipped_count == 0
    assert len(mirror.run_results) == 9
    assert len({item.item_id for item in mirror.items}) == 130


# ---------------------------------------------------------------------------
# Dry-run plan: shape, and zero network I/O (gateway-construction spy).
# ---------------------------------------------------------------------------


def test_build_reference_dry_run_plan_shape(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))

    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    plan = gw.build_reference_dry_run_plan(mirror)

    assert plan["runStatus"] == "DRY_RUN"
    assert plan["executionAuthorized"] is False
    assert plan["remoteAccessAttempted"] is False
    assert plan["datasetName"] == "ref-test-dev"
    assert plan["totalItemCount"] == 3
    assert plan["totalSkippedCount"] == 1
    assert plan["runs"] == [
        {"runId": "run_a", "itemCount": 3, "skippedTurns": [4]}
    ]
    assert plan["sampleItemIds"] == [
        "run_a-t01",
        "run_a-t02",
        "run_a-t03",
    ]


def test_build_reference_dry_run_plan_sample_item_ids_capped_at_five(
    tmp_path: Path,
) -> None:
    dump = _sample_dump(
        runId="run_long",
        messages=[
            message
            for turn_no in range(1, 8)
            for message in (
                {"turnNo": turn_no, "role": "user", "text": f"user {turn_no}"},
                {"turnNo": turn_no, "role": "character", "text": f"char {turn_no}"},
            )
        ],
    )
    _write_dump(tmp_path, "run_long.json", dump)

    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    plan = gw.build_reference_dry_run_plan(mirror)

    assert plan["totalItemCount"] == 7
    assert len(plan["sampleItemIds"]) == 5
    assert plan["sampleItemIds"] == [
        "run_long-t01",
        "run_long-t02",
        "run_long-t03",
        "run_long-t04",
        "run_long-t05",
    ]


def test_dry_run_path_never_constructs_the_langfuse_gateway(tmp_path: Path) -> None:
    """Spy: building the mirror + dry-run plan must not touch the network gateway."""

    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))

    with patch.object(
        gw.LangfuseLivePlayReferenceGateway,
        "__init__",
        side_effect=AssertionError("gateway must not be constructed during a dry run"),
    ):
        mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
        plan = gw.build_reference_dry_run_plan(mirror)

    assert plan["remoteAccessAttempted"] is False


# ---------------------------------------------------------------------------
# Gateway sync: idempotent upsert semantics via an injected fake client
# (mirrors tests/test_langfuse_split_dataset.py's FakeLangfuseClient).
# ---------------------------------------------------------------------------


class NotFoundError(Exception):
    pass


class _FakeLangfuseClient:
    def __init__(self) -> None:
        self.dataset: Any = None
        self.items: list[Any] = []
        self.flush_count = 0

    def get_dataset(self, name: str) -> Any:
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        self.dataset = SimpleNamespace(
            id="live-play-reference-dataset-1", items=self.items, **kwargs
        )
        return self.dataset

    def create_dataset_item(self, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        item = SimpleNamespace(**kwargs)
        self.items.append(item)
        return item

    def flush(self) -> None:
        self.flush_count += 1


def test_gateway_sync_is_idempotent_created_then_unchanged(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))
    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    client = _FakeLangfuseClient()
    gateway = gw.LangfuseLivePlayReferenceGateway(client)

    created = gateway.sync(mirror)
    unchanged = gateway.sync(mirror)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == unchanged.item_count == 3
    assert created.dataset_id == unchanged.dataset_id == "live-play-reference-dataset-1"
    assert client.flush_count == 1
    assert client.dataset.metadata["golden"] is False
    assert client.dataset.metadata["kind"] == "REFERENCE"


def test_gateway_sync_creates_items_with_no_expected_output(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))
    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    client = _FakeLangfuseClient()
    gateway = gw.LangfuseLivePlayReferenceGateway(client)

    gateway.sync(mirror)

    assert len(client.items) == 3
    for item in client.items:
        assert item.expected_output is None
        assert item.dataset_name == "ref-test-dev"
    by_id = {item.id: item for item in client.items}
    assert by_id["run_a-t01"].input["userMessage"] == "안녕하세요"
    assert by_id["run_a-t01"].metadata["referenceOnly"] is True


def test_gateway_sync_rejects_dataset_name_containing_golden(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))
    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    # Tamper with the mirror post-construction to prove the gateway itself
    # also enforces the guard, not only the mirror builder.
    tampered = gw.LivePlayReferenceMirror(
        dataset_name="ref-golden-dev",
        description=mirror.description,
        metadata=mirror.metadata,
        items=mirror.items,
        run_results=mirror.run_results,
    )
    client = _FakeLangfuseClient()
    gateway = gw.LangfuseLivePlayReferenceGateway(client)

    with pytest.raises(gw.LivePlayReferenceError):
        gateway.sync(tampered)


def test_gateway_sync_detects_item_content_drift_and_raises(tmp_path: Path) -> None:
    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))
    mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")
    client = _FakeLangfuseClient()
    gateway = gw.LangfuseLivePlayReferenceGateway(client)
    gateway.sync(mirror)

    # Same source directory and dataset name, but the underlying file changed
    # (e.g. a re-capture overwrote it) — item content now disagrees with what
    # is already on the remote, so this must not silently overwrite.
    changed_dump = _sample_dump(runId="run_a")
    changed_dump["messages"][0]["text"] = "다른 인사말"
    _write_dump(tmp_path, "run_a.json", changed_dump)
    drifted_mirror = gw.build_reference_mirror(tmp_path, "ref-test-dev")

    assert drifted_mirror.metadata == mirror.metadata  # isolates item-level drift only
    with pytest.raises(gw.LivePlayReferenceError):
        gateway.sync(drifted_mirror)


# ---------------------------------------------------------------------------
# CLI registration — thin wiring: build_reference_mirror -> dry-run plan, or
# LangfuseLivePlayReferenceGateway(...).sync(mirror) under --execute.
# ---------------------------------------------------------------------------


def test_cli_registers_sync_langfuse_live_play_reference_subcommand() -> None:
    from relationship_quest_eval.cli import _parser

    parser = _parser()
    args = parser.parse_args(["sync-langfuse-live-play-reference"])

    assert args.command == "sync-langfuse-live-play-reference"
    assert args.source_dir == gw.DEFAULT_SOURCE_DIR
    assert args.dataset_name == gw.DEFAULT_DATASET_NAME
    assert args.execute is False


def test_cli_parses_source_dir_dataset_name_and_execute_overrides(tmp_path: Path) -> None:
    from relationship_quest_eval.cli import _parser

    parser = _parser()
    args = parser.parse_args(
        [
            "sync-langfuse-live-play-reference",
            "--source-dir",
            str(tmp_path),
            "--dataset-name",
            "ref-custom-dev",
            "--execute",
        ]
    )

    assert args.source_dir == tmp_path
    assert args.dataset_name == "ref-custom-dev"
    assert args.execute is True


def test_cli_dry_run_prints_plan_and_never_constructs_the_gateway(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from relationship_quest_eval.cli import main

    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))

    from_environment_calls: list[None] = []

    class _UnreachableGateway:
        @classmethod
        def from_environment(cls):
            from_environment_calls.append(None)
            raise AssertionError("dry run must not construct the Langfuse gateway")

    # Same spy pattern as tests/test_evaluation_cli.py's judge-report dotenv/network
    # ordering test: patching the gateway class out (rather than only asserting on
    # exit code / output shape) is what actually distinguishes "never touched the
    # network" from "touched it and happened to still produce dry-run-shaped output."
    monkeypatch.setattr(
        "relationship_quest_eval.cli.LangfuseEvaluationGateway",
        _UnreachableGateway,
    )

    exit_code = main(
        [
            "sync-langfuse-live-play-reference",
            "--source-dir",
            str(tmp_path),
            "--dataset-name",
            "ref-cli-test-dev",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert from_environment_calls == []
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["remoteAccessAttempted"] is False
    assert output["datasetName"] == "ref-cli-test-dev"
    assert output["totalItemCount"] == 3
    assert output["totalSkippedCount"] == 1
    assert output["runs"] == [{"runId": "run_a", "itemCount": 3, "skippedTurns": [4]}]


def test_cli_rejects_golden_dataset_name_before_any_dry_run_output(
    tmp_path: Path, capsys
) -> None:
    from relationship_quest_eval.cli import main

    _write_dump(tmp_path, "run_a.json", _sample_dump(runId="run_a"))

    exit_code = main(
        [
            "sync-langfuse-live-play-reference",
            "--source-dir",
            str(tmp_path),
            "--dataset-name",
            "ref-live-play-golden-dev",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    # LivePlayReferenceError subclasses ValueError, so it lands in main()'s existing
    # catch-all — no new except clause needed in cli.py for this guard to surface.
    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "golden" in output["error"].lower()

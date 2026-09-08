from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path

import pytest

from relationship_quest_eval.loader import (
    GoldenDatasetError,
    GoldenDatasetLoader,
)
from relationship_quest_eval.models import GoldenCaseType, GoldenSplit
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-technical-v1"


def test_seed_dataset_has_expected_snapshot_and_holdout() -> None:
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    counts = Counter(case.case_type for case in snapshot.cases)

    assert snapshot.manifest.dataset_id == "core-seed-technical"
    assert snapshot.manifest.version == "1.0.0"
    assert snapshot.manifest.status == "DRAFT_TECHNICAL"
    assert snapshot.manifest_hash == (
        "82d61fa77733b38585bc480b8b5bb4d9426f6ca4cff965c1e9e31e82023f0602"
    )
    assert counts == {GoldenCaseType.TURN: 24, GoldenCaseType.ADVERSARIAL: 10}
    assert sum(case.split is GoldenSplit.HOLDOUT for case in snapshot.cases) == 7


def test_effective_cases_inherit_review_contract_from_manifest() -> None:
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    case = snapshot.case_map()["first_meeting_musical_tease_01"]

    assert case.chapter_id == "FIRST_MEETING_CAFE"
    assert case.scene_key == "CAFE_FIRST_MEETING"
    assert "core_turn_proposal_valid" in case.required_invariants
    assert "persona_consistency" in case.rubric
    assert "immediate_love_confession" in case.forbidden_outcomes


def test_duplicate_case_id_invalidates_dataset(tmp_path: Path) -> None:
    copied = tmp_path / "dataset"
    shutil.copytree(DATASET_DIR, copied)
    turn_path = copied / "turn-cases.jsonl"
    first_line = turn_path.read_text().splitlines()[0]
    with turn_path.open("a") as handle:
        handle.write(f"\n{first_line}\n")

    with pytest.raises(GoldenDatasetError, match="duplicate case IDs|case count mismatch"):
        GoldenDatasetLoader().load(copied)

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from relationship_quest_eval.cross_chapter_journey import (
    load_cross_chapter_journey,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.r5_candidate import (
    EXPERIMENT_ARM_SCHEMA_VERSION,
    ExperimentArmManifestError,
    load_r5_experiment_arms,
)

PROJECT_ROOT = repo_root()
JOURNEY_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
ARMS_DIR = PROJECT_ROOT / "data" / "evaluation" / "persona-r5-cross-chapter-candidate-v1"


def _copy_assets(tmp_path: Path) -> tuple[Path, Path, Path]:
    project = tmp_path / "project"
    shutil.copytree(PROJECT_ROOT / "data", project / "data")
    return (
        project,
        project / "data" / "evaluation" / JOURNEY_DIR.name,
        project / "data" / "evaluation" / ARMS_DIR.name,
    )


def _rewrite_arms(directory: Path, mutate) -> None:
    path = directory / "manifest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def test_load_r5_experiment_arms_pins_reproducible_symmetric_inputs() -> None:
    journey = load_cross_chapter_journey(JOURNEY_DIR)
    snapshot = load_r5_experiment_arms(
        ARMS_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=journey,
    )

    assert snapshot.schema_version == EXPERIMENT_ARM_SCHEMA_VERSION
    assert snapshot.candidate_id == "han-seoyun-persona-r5-carryover-v1"
    assert snapshot.baseline.journey_dataset == snapshot.candidate.journey_dataset
    assert snapshot.baseline.model_configs == snapshot.candidate.model_configs
    assert len(snapshot.baseline.prompt_definitions) == 9
    assert len(snapshot.candidate.prompt_definitions) == 9
    assert snapshot.baseline.persona_revision == "han-seoyun-musical-r4"
    assert snapshot.candidate.persona_revision == "han-seoyun-musical-r5"
    assert tuple(pin.chapter_id for pin in snapshot.candidate.relationship_profiles) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert snapshot.remote_prompt_versions == ()
    assert snapshot.remote_dataset_run_id is None
    assert snapshot.manifest_hash == (
        "1590faad22c1923a3901d2300c3cc4729f0a68415c0799bb398777cdcd12857c"
    )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda payload: payload["candidate"]["journeyDataset"].__setitem__(
                "manifestHash", "0" * 64
            ),
            "same journey dataset",
        ),
        (
            lambda payload: payload["candidate"]["modelConfigs"][0].__setitem__("digest", "0" * 64),
            "same model configs",
        ),
        (
            lambda payload: payload["candidate"].__setitem__("unknown", True),
            "fields differ",
        ),
        (
            lambda payload: payload["candidate"].__setitem__("personaDigest", "0" * 64),
            "persona digest drift",
        ),
        (
            lambda payload: payload["baseline"]["promptDefinitions"][6].__setitem__(
                "templateDigest", "0" * 64
            ),
            "local prompt blueprint drift",
        ),
        (
            lambda payload: payload["candidate"]["promptDefinitions"][0].__setitem__(
                "name",
                "relationship-quest/candidates/han-seoyun-r5/first-meeting/wrong",
            ),
            "local prompt blueprint drift",
        ),
        (
            lambda payload: payload["baseline"]["promptDefinitions"][0].__setitem__(
                "bindingMode", "unmanaged"
            ),
            "baseline Ch1/Ch2 binding mode differs",
        ),
        (
            lambda payload: payload.__setitem__("plannedLangfuseLabel", "production"),
            "planned Langfuse label differs",
        ),
        (
            lambda payload: payload.__setitem__("candidateId", "different-candidate"),
            "candidate identity differs",
        ),
    ],
)
def test_arm_loader_rejects_asymmetry_unknown_fields_and_digest_drift(
    tmp_path: Path, mutation, message: str
) -> None:
    project, journey_dir, arms_dir = _copy_assets(tmp_path)
    journey = load_cross_chapter_journey(journey_dir)
    _rewrite_arms(arms_dir, mutation)

    with pytest.raises(ExperimentArmManifestError, match=message):
        load_r5_experiment_arms(
            arms_dir,
            project_root=project,
            journey_snapshot=journey,
        )

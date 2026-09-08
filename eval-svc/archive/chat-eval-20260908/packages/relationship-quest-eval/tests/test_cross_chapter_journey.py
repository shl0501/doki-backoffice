from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from relationship_quest_eval.cross_chapter_journey import (
    CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION,
    CrossChapterJourneyError,
    load_cross_chapter_journey,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
EXPECTED_CHAPTERS = (
    "FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG",
)
NEGATIVE_CASES = ("blocker", "missing_prerequisite", "low_readiness", "no_terminal")


def _copy_dataset(tmp_path: Path) -> Path:
    target_root = tmp_path / "evaluation"
    shutil.copytree(PROJECT_ROOT / "data" / "evaluation", target_root)
    return target_root / DATASET_DIR.name


def _rewrite_manifest(directory: Path, mutate) -> None:
    path = directory / "manifest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _rewrite_first_journey(directory: Path, mutate) -> None:
    path = directory / "journeys.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    payload = json.loads(lines[0])
    mutate(payload)
    lines[0] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_load_cross_chapter_journey_pins_exact_materialized_source() -> None:
    snapshot = load_cross_chapter_journey(DATASET_DIR)

    assert snapshot.manifest.schema_version == CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION
    assert snapshot.manifest.dataset_id == "core-cross-chapter-journey"
    assert snapshot.manifest.version == "1"
    assert snapshot.manifest_hash == (
        "f2834bf43b09c6afa2c6e5cdbbdeae35a2c243cbc1db495c398b720bbdaf6326"
    )
    assert len(snapshot.journeys) == 14
    journey = snapshot.journey_map()["r5_cross_chapter_continuous_acceptance_01"]
    assert journey.journey_id == "r5_cross_chapter_continuous_acceptance_01"
    assert tuple(chapter.chapter_id for chapter in journey.chapters) == EXPECTED_CHAPTERS
    assert tuple(attempt.attempt_id for attempt in journey.chapters[1].attempts) == (
        "ch2-early-fail",
        "ch2-pass",
    )
    assert journey.chapters[1].attempts[0].expectation.required_reason_codes == (
        "FAIL_BEFORE_SHOW",
    )
    assert journey.chapters[1].attempts[1].authored_probe_turn_nos == (3, 4)
    assert "달빛 도서관" not in journey.chapters[1].attempts[1].turns[2].user_message
    assert "달빛 도서관으로 정하니" in (journey.chapters[1].attempts[1].turns[3].user_message)
    assert journey.content_digest == (
        "26c8c67d44c19f0ff03e5601a1ee0c939f161dc347bd49d83f0e7dec9f466281"
    )
    assert snapshot.journey_map()[journey.journey_id] is journey
    assert snapshot.dataset_item_id(journey.journey_id) == ("934b5931-7e91-5eb0-9b44-0d3a2bbb7262")


def test_journey_suite_covers_recall_scene_boundary_repair_and_negative_matrix() -> None:
    snapshot = load_cross_chapter_journey(DATASET_DIR)
    journeys = snapshot.journey_map()
    probe = journeys["r5_cross_chapter_recall_repair_scene_boundary_pass_01"]

    assert probe.chapters[1].attempts[0].authored_probe_turn_nos == (6,)
    assert "지난 카페" in probe.chapters[1].attempts[0].turns[5].user_message
    assert probe.chapters[2].attempts[0].authored_probe_turn_nos == (1,)
    assert "공연장과 달리 오늘은 야장" in (probe.chapters[2].attempts[0].turns[0].user_message)
    for chapter_id in EXPECTED_CHAPTERS:
        prefix = f"r5_cross_chapter_{chapter_id.lower()}_"
        assert {
            journey_id.removeprefix(prefix).removesuffix("_01")
            for journey_id in journeys
            if journey_id.startswith(prefix)
        } == set(NEGATIVE_CASES)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda payload: payload.__setitem__("unknown", True), "fields differ"),
        (
            lambda payload: payload.__setitem__("journeyFiles", ["../journeys.jsonl"]),
            "unsafe",
        ),
        (
            lambda payload: payload["sourceDatasets"][0].__setitem__("manifestHash", "0" * 64),
            "source dataset hash drift",
        ),
    ],
)
def test_manifest_rejects_unknown_unsafe_and_source_drift(
    tmp_path: Path, mutation, message: str
) -> None:
    directory = _copy_dataset(tmp_path)
    _rewrite_manifest(directory, mutation)

    with pytest.raises(CrossChapterJourneyError, match=message):
        load_cross_chapter_journey(directory)


def test_journey_rejects_duplicate_id(tmp_path: Path) -> None:
    directory = _copy_dataset(tmp_path)
    path = directory / "journeys.jsonl"
    first = path.read_text(encoding="utf-8").splitlines()[0]
    path.write_text(f"{first}\n{first}\n", encoding="utf-8")

    with pytest.raises(CrossChapterJourneyError, match="duplicate journeyId"):
        load_cross_chapter_journey(directory)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda payload: payload["chapters"].reverse(),
            "chapter order",
        ),
        (
            lambda payload: payload["chapters"][1]["initialRelationshipState"].__setitem__(
                "stage", "STRANGER"
            ),
            "stage",
        ),
        (
            lambda payload: payload["chapters"][0]["attempts"][0]["turns"][0].__setitem__(
                "userMessage", "materialized drift"
            ),
            "materialized source drift",
        ),
        (
            lambda payload: payload["chapters"][0]["attempts"][0].__setitem__("unexpected", True),
            "fields differ",
        ),
    ],
)
def test_journey_rejects_order_stage_materialization_and_unknown_fields(
    tmp_path: Path, mutation, message: str
) -> None:
    directory = _copy_dataset(tmp_path)
    _rewrite_first_journey(directory, mutation)

    with pytest.raises(CrossChapterJourneyError, match=message):
        load_cross_chapter_journey(directory)


def test_explicit_authored_probe_turn_may_change_its_intent_and_user_message(
    tmp_path: Path,
) -> None:
    directory = _copy_dataset(tmp_path)

    def mutate(payload) -> None:
        attempt = payload["chapters"][2]["attempts"][0]
        attempt["authoredProbeTurnNos"] = [3]
        attempt["turns"][2]["intent"] = "recall_prior_performance_before_check_in"
        attempt["turns"][2]["userMessage"] = (
            "지난 공연에서 이름을 되찾는 장면 얘기했잖아요. 오늘 마감은 좀 어땠어요?"
        )

    _rewrite_first_journey(directory, mutate)

    snapshot = load_cross_chapter_journey(directory)
    attempt = snapshot.journeys[0].chapters[2].attempts[0]
    assert attempt.authored_probe_turn_nos == (3,)


def test_terminal_fail_prefix_is_valid_but_downstream_after_fail_is_rejected(
    tmp_path: Path,
) -> None:
    valid_directory = _copy_dataset(tmp_path / "valid")

    def make_fail_prefix(payload) -> None:
        payload["chapters"][1]["attempts"] = payload["chapters"][1]["attempts"][:1]
        payload["chapters"] = payload["chapters"][:2]

    _rewrite_first_journey(valid_directory, make_fail_prefix)
    snapshot = load_cross_chapter_journey(valid_directory)
    assert len(snapshot.journeys[0].chapters) == 2

    invalid_directory = _copy_dataset(tmp_path / "invalid")

    def leave_downstream_after_fail(payload) -> None:
        payload["chapters"][1]["attempts"] = payload["chapters"][1]["attempts"][:1]

    _rewrite_first_journey(invalid_directory, leave_downstream_after_fail)
    with pytest.raises(CrossChapterJourneyError, match="downstream chapter"):
        load_cross_chapter_journey(invalid_directory)


def test_relationship_axis_rejects_boolean(tmp_path: Path) -> None:
    directory = _copy_dataset(tmp_path)
    _rewrite_first_journey(
        directory,
        lambda payload: payload["chapters"][0]["initialRelationshipState"].__setitem__(
            "trust", True
        ),
    )

    with pytest.raises(CrossChapterJourneyError, match="relationship axis"):
        load_cross_chapter_journey(directory)

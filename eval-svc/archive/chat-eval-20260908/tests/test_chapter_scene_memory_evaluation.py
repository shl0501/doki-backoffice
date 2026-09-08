from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_prepare_is_offline_pairs_real_compiler_inputs_and_limits_calls(tmp_path):
    from scripts import evaluate_chapter_scene_memory as evaluation

    output = tmp_path / "comparison"
    plan = evaluation.prepare(ROOT, output)
    rows = json.loads((output / "requests.json").read_text())
    assert plan["maximumActorCalls"] == 36
    assert plan["maximumProviderAttempts"] == 36
    assert len(rows) == 36
    assert len({row["caseId"] for row in rows}) == 6
    assert {row["arm"] for row in rows} == {"baseline", "rules_only", "candidate"}
    assert {row["sample"] for row in rows} == {1, 2}
    assert {row["frameRevision"] for row in rows} == {
        "split-frame-r5-v27",
        "split-frame-r5-v28-rules-only-eval",
        "split-frame-r5-v28",
    }
    assert {row["questRevision"] for row in rows if row["arm"] == "baseline"} == {
        "park-sera-quest-v26"
    }
    assert {row["questRevision"] for row in rows if row["arm"] != "baseline"} == {
        "park-sera-quest-v29"
    }
    assert {row["bundleRevision"] for row in rows if row["arm"] == "baseline"} == {
        "park-sera-date-hotel-lounge-r17"
    }
    assert {row["bundleRevision"] for row in rows if row["arm"] != "baseline"} == {
        "park-sera-date-hotel-lounge-r18"
    }
    assert [row["arm"] for row in rows[:6]] == [
        "baseline", "rules_only", "candidate",
        "candidate", "rules_only", "baseline",
    ]
    assert all(row["messages"][-1]["role"] == "user" for row in rows)
    paired = {}
    for row in rows:
        paired.setdefault((row["caseId"], row["sample"]), {})[row["arm"]] = row
    for pair in paired.values():
        assert pair["baseline"]["messages"][-1] == pair["candidate"]["messages"][-1]
        assert pair["baseline"]["messages"][-1] == pair["rules_only"]["messages"][-1]
        assert pair["baseline"]["archiveDigests"] == pair["candidate"]["archiveDigests"]
        assert pair["baseline"]["archiveDigests"] == pair["rules_only"]["archiveDigests"]
        assert pair["baseline"]["modelConfigDigest"] == pair["candidate"]["modelConfigDigest"]
        assert pair["baseline"]["modelConfigDigest"] == pair["rules_only"]["modelConfigDigest"]
        assert pair["baseline"]["messages"] != pair["candidate"]["messages"]
        assert pair["baseline"]["messages"] != pair["rules_only"]["messages"]
        assert pair["rules_only"]["messages"] != pair["candidate"]["messages"]
    assert {row["category"] for row in rows} >= {
        "scene_action_leak", "historical_recall", "explicit_carryover",
        "current_chapter_continuity", "poisoned_history", "persistent_possession"
    }
    with pytest.raises(FileExistsError):
        evaluation.prepare(ROOT, output)


def test_main_integration_preserves_all_frozen_requests_except_content_revision_labels(tmp_path):
    from scripts import evaluate_chapter_scene_memory as evaluation

    frozen_output = ROOT / "outputs/chapter-scene-memory-20260907"
    frozen_plan = json.loads((frozen_output / "plan.json").read_text())
    frozen_rows = json.loads((frozen_output / "requests.json").read_text())
    assert evaluation.digest(frozen_rows) == frozen_plan["requestsHash"]

    output = tmp_path / "main-integration-comparison"
    evaluation.prepare(ROOT, output)
    current_rows = json.loads((output / "requests.json").read_text())
    assert len(current_rows) == len(frozen_rows) == 36
    for original, current in zip(frozen_rows, current_rows, strict=True):
        baseline = original["arm"] == "baseline"
        assert current == {
            **original,
            "questRevision": "park-sera-quest-v26" if baseline else "park-sera-quest-v29",
            "chapterRevision": (
                "park-sera-date-hotel-lounge-v22"
                if baseline
                else "park-sera-date-hotel-lounge-v25"
            ),
        }


def test_prepare_rejects_active_candidate_quest_drift(tmp_path, monkeypatch):
    from scripts import evaluate_chapter_scene_memory as evaluation

    source = evaluation.FileContentSource(ROOT / "data")
    baseline = evaluation.resolve_quest(source, evaluation.BASE_QUEST)
    monkeypatch.setattr(evaluation, "quest_for_character_uid", lambda *_: baseline)

    with pytest.raises(ValueError, match="active candidate quest"):
        evaluation.prepare(ROOT, tmp_path / "comparison")


def test_request_mutation_is_rejected_before_provider_access(tmp_path):
    from scripts import evaluate_chapter_scene_memory as evaluation

    output = tmp_path / "comparison"
    evaluation.prepare(ROOT, output)
    requests = output / "requests.json"
    rows = json.loads(requests.read_text())
    rows[0]["messages"][-1]["content"] = "changed after dry-run"
    requests.write_text(json.dumps(rows, ensure_ascii=False))
    with pytest.raises(ValueError, match="frozen"):
        evaluation.load_frozen(output)

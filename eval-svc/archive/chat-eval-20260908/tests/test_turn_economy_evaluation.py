from __future__ import annotations

import json
import lzma
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_served_v27_matches_every_frozen_length_candidate() -> None:
    from scripts import evaluate_turn_economy as evaluation

    with lzma.open(ROOT / "outputs/turn-economy-20260907-d/requests.json.xz", "rt") as stream:
        frozen = {(r["caseId"], r["arm"]): r for r in json.load(stream)}
    rows = evaluation.build_cases(ROOT, include_served_messages=True)
    assert len(rows) == 70
    for row in rows:
        assert row["compiledFromFrame"] == "split-frame-r5-v27"
        assert row["messages"] == frozen[row["caseId"], "baseline"]["messages"]
        assert row["servedMessages"] == frozen[row["caseId"], "candidate"]["messages"]
        assert row["modelConfigDigest"] == frozen[row["caseId"], "candidate"]["modelConfigDigest"]


def test_v27_reconstruction_ignores_advanced_active_quest_pointers(monkeypatch) -> None:
    from scripts import evaluate_turn_economy as evaluation

    original = evaluation.natural.FileContentSource.pointer

    def advanced_pointer(source, kind: str, key: str) -> str:
        if kind == "quest":
            return "future-active-quest-v28"
        return original(source, kind, key)

    monkeypatch.setattr(evaluation.natural.FileContentSource, "pointer", advanced_pointer)
    with lzma.open(ROOT / "outputs/turn-economy-20260907-d/requests.json.xz", "rt") as stream:
        frozen = {(r["caseId"], r["arm"]): r for r in json.load(stream)}

    rows = evaluation.build_cases(ROOT, include_served_messages=True)

    assert len(rows) == 70
    for row in rows:
        assert row["compiledFromFrame"] == "split-frame-r5-v27"
        assert row["messages"] == frozen[row["caseId"], "baseline"]["messages"]
        assert row["servedMessages"] == frozen[row["caseId"], "candidate"]["messages"]


def test_priority_replacement_preserves_dialogue_and_character_voice() -> None:
    from scripts import evaluate_turn_economy as evaluation

    rows = evaluation.build_cases(ROOT)
    source = rows[0]["messages"]
    old = "[CURRENT_RESPONSE_PRIORITY]\nold\n{character_voice}"
    new = "[CURRENT_RESPONSE_PRIORITY]\nnew\n{character_voice}"
    messages = [dict(m) for m in source]
    messages[0]["content"] = "unchanged prefix\n" + old.format(character_voice="unique voice")
    result = evaluation.replace_priority(messages, old, new, "인물", "unique voice")

    assert result[0]["content"] == "unchanged prefix\n" + new.format(character_voice="unique voice")
    assert result[1:] == messages[1:]
    assert messages[0]["content"].endswith("old\nunique voice")
    assert source[0]["role"] == "system"


def test_v27_reconstruction_rejects_unmeasured_priority_change(monkeypatch) -> None:
    from scripts import evaluate_turn_economy as evaluation

    original = Path.read_text

    def changed_priority(path: Path, *args, **kwargs):
        text = original(path, *args, **kwargs)
        if path.name == "split-frame-r5-v27.json":
            frame = json.loads(text)
            frame["writer"]["currentResponsePriority"] += "\nUnmeasured instruction."
            return json.dumps(frame)
        return text

    monkeypatch.setattr(Path, "read_text", changed_priority)
    with pytest.raises(ValueError, match="v27 priority differs"):
        evaluation.build_cases(ROOT)


def test_replacement_rejects_missing_or_ambiguous_system_match() -> None:
    from scripts import evaluate_turn_economy as evaluation

    for content in ("no match", "old old"):
        with pytest.raises(ValueError, match="exactly once"):
            evaluation.replace_priority(
                [{"role": "system", "content": content}], "old", "new", "인물", "voice"
            )


def test_prepare_is_offline_balanced_and_refuses_evidence_overwrite(tmp_path: Path) -> None:
    from scripts import evaluate_turn_economy as evaluation

    output = tmp_path / "experiment"
    plan = evaluation.prepare(ROOT, output)
    rows = json.loads((output / "requests.json").read_text())

    assert plan["maximumActorCalls"] == 140
    assert len(rows) == 140
    assert {row["split"] for row in rows} == {"development", "confirmation"}
    assert sum(row["split"] == "development" for row in rows) == 60
    assert all(row["modelConfigVersion"] == evaluation.MODEL for row in rows)
    assert len({row["caseId"] for row in rows}) == 70
    for split in ("development", "confirmation"):
        part = [row for row in rows if row["split"] == split]
        assert len({row["character"] for row in part}) == 5
        assert {row["chapter"] for row in part} == {1, 2, 3, 4}
    paired = {}
    for row in rows:
        paired.setdefault(row["caseId"], {})[row["arm"]] = row
    for pair in paired.values():
        assert pair["baseline"]["messages"][1:] == pair["candidate"]["messages"][1:]
        assert pair["baseline"]["messages"][0] != pair["candidate"]["messages"][0]

    with pytest.raises(FileExistsError):
        evaluation.prepare(ROOT, output)


def test_loading_rejects_mutated_requests_before_any_provider_call(tmp_path: Path) -> None:
    from scripts import evaluate_turn_economy as evaluation

    output = tmp_path / "experiment"
    evaluation.prepare(ROOT, output)
    path = output / "requests.json"
    rows = json.loads(path.read_text())
    rows[0]["messages"][-1]["content"] = "changed after freeze"
    path.write_text(json.dumps(rows, ensure_ascii=False))

    with pytest.raises(ValueError, match="hash"):
        evaluation.load_frozen(output)

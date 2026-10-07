"""The committed emotion script seed and the verify-or-insert loader (scripted executor)."""

import copy
import json

import pytest

from app.commands.seed_emotion_scripts import (
    ScriptSeedError,
    load_bundles,
    print_plan,
    select_seed_files,
    validate_script_seed,
)
from app.db.emotion_script_seeds import (
    ScriptSeedBundle,
    seed_emotion_script_bundles,
    seed_line_id,
    seed_lines,
)
from app.domain.voice.emotion_map import EMOTION_IDS
from app.resources import EMOTION_SCRIPT_SEED_DIR
from tests.fakes import FakeExecutor


def load(name: str = "ko.json") -> dict:
    return json.loads((EMOTION_SCRIPT_SEED_DIR / name).read_text(encoding="utf-8"))


def test_the_committed_korean_seed_keeps_the_old_pool_shape() -> None:
    seed = validate_script_seed(load(), file="ko.json")
    assert seed["language"] == "ko"
    assert list(seed["emotions"]) == EMOTION_IDS
    # Index 0 is the former signature line, then the eight former pool lines, each carrying its
    # own cue tags from the axis ladder (the pipeline never adds any; neutral's empty rung gets
    # [calm]).
    for emotion in EMOTION_IDS:
        lines = seed["emotions"][emotion]
        assert len(lines) == 9
        assert all(line.startswith("[") for line in lines)
    assert len(seed["validation"]) == 5
    assert len(seed["design"]) == 3 and all(not t.startswith("[") for t in seed["design"])
    assert select_seed_files(EMOTION_SCRIPT_SEED_DIR, None) == [
        "en.json",
        "hi.json",
        "ja.json",
        "ko.json",
    ]


@pytest.mark.parametrize("name", ["en.json", "ja.json", "hi.json"])
def test_localized_seeds_follow_the_same_shape(name: str) -> None:
    seed = validate_script_seed(load(name), file=name)
    assert seed["language"] == name.removesuffix(".json")
    for emotion in EMOTION_IDS:
        lines = seed["emotions"][emotion]
        assert len(lines) == 9 and all(line.startswith("[") for line in lines)
    assert len(seed["validation"]) == 5


def test_hindi_seed_has_localized_unique_lines_and_plain_design_presets() -> None:
    from app.db.emotion_script_rules import check_siblings, validate_script_line

    seed = validate_script_seed(load("hi.json"), file="hi.json")
    lines = seed_lines(seed)
    assert len(lines) == 5 + 3 + 9 * 7
    assert len({line["id"] for line in lines}) == len(lines)
    held_out = [{"text": text} for text in seed["validation"]]
    for emotion in EMOTION_IDS:
        siblings = []
        for text in seed["emotions"][emotion]:
            check_siblings(text, siblings, kind="emotion", held_out=held_out)
            siblings.append({"text": text})
    for line in lines:
        assert line["language"] == "hi"
        assert any("\u0900" <= char <= "\u097f" for char in line["text"])
        checked = validate_script_line(line["text"], kind=line["kind"])
        assert checked["tagged"] == (line["kind"] == "emotion")


def test_seed_lines_carry_positions_and_content_derived_ids() -> None:
    lines = seed_lines(validate_script_seed(load(), file="ko.json"))
    assert len(lines) == 5 + 3 + 9 * 7
    assert [line["position"] for line in lines[:5]] == [0, 1, 2, 3, 4]
    assert [line["kind"] for line in lines[5:8]] == ["design"] * 3
    neutral = [line for line in lines if line["emotion"] == "neutral"]
    assert [line["position"] for line in neutral] == list(range(9))
    assert lines[0]["id"] == seed_line_id("ko", "validation", None, lines[0]["text"])
    assert len({line["id"] for line in lines}) == len(lines)


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda s: s.update(version=2), "version"),
        (lambda s: s.update(language="Korean"), "language"),
        (lambda s: s["emotions"].pop("sad"), "sad"),
        (lambda s: s["emotions"].update(joy=["x"]), "joy"),
        (lambda s: s.update(validation=[]), "validation"),
        (lambda s: s["emotions"]["sad"].append("짧은 줄."), "line-too-short"),
        (lambda s: s["emotions"]["sad"].append(s["emotions"]["sad"][1]), "두 번"),
        (
            lambda s: s["validation"].append(
                "[sad]검증 줄에 태그가 있으면 안 된다 안 된다 안 된다 안 된다 안"
            ),
            "embedded",
        ),
    ],
)
def test_seed_validation_refuses_bad_files(mutate, match: str) -> None:
    seed = load()
    mutate(seed)
    with pytest.raises(ScriptSeedError, match=match):
        validate_script_seed(seed, file="ko.json")


def test_load_bundles_refuses_two_files_for_one_language(tmp_path) -> None:
    for name in ("a.json", "b.json"):
        (tmp_path / name).write_text(json.dumps(load(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ScriptSeedError, match="겹칩니다"):
        load_bundles(tmp_path, ["a.json", "b.json"])


async def test_loader_inserts_missing_rows_and_verifies_present_ones() -> None:
    bundle = ScriptSeedBundle("ko.json", validate_script_seed(load(), file="ko.json"))
    expected = seed_lines(bundle.config)
    present = {expected[0]["text"], expected[7]["text"]}

    def lookup(_sql: str, params: dict) -> list[dict]:
        return [{"id": "x"}] if params["text"] in present else []

    db = FakeExecutor().on(r"^select id from emotion_script_lines", lookup)
    (result,) = await seed_emotion_script_bundles(db, [bundle])  # type: ignore[arg-type]

    assert result == {
        "file": "ko.json",
        "language": "ko",
        "inserted": len(expected) - 2,
        "verified": 2,
    }
    assert db.transactions == 1
    inserts = [params for sql, params in db.calls if sql.startswith("insert")]
    assert len(inserts) == len(expected) - 2
    assert inserts[0]["kind"] == "validation" and inserts[0]["position"] == 1
    assert {row["emotion"] for row in inserts if row["kind"] == "emotion"} == set(EMOTION_IDS)


def test_print_plan_counts_tagged_lines(capsys: pytest.CaptureFixture[str]) -> None:
    bundle = ScriptSeedBundle(
        "ko.json", validate_script_seed(copy.deepcopy(load()), file="ko.json")
    )
    import sys

    print_plan([bundle], dry_run=True, out=sys.stdout)
    printed = capsys.readouterr().out
    assert "언어 ko (ko.json) — 감정 줄 63(태그 63) · 검증 줄 5 · 디자인 줄 3" in printed

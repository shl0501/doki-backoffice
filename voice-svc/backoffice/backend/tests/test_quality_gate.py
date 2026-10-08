"""Content and naturalness gates: transcript rates, pool pass marks, one clip's verdicts."""

import pytest

from app.domain.voice.quality_gate import (
    edit_counts,
    judge_mos,
    judge_transcript,
    normalize,
    quality_thresholds,
    split_rates,
)


def test_normalization_drops_punctuation_and_cjk_spaces() -> None:
    assert normalize("나, 지금  숨이 좀 가빠…!", "ko") == "나지금숨이좀가빠"
    assert normalize("Ｈello,  World!", "en") == "hello world"
    assert normalize("  ", "ko") == ""


def test_edit_counts_prefer_a_substitution_over_a_delete_plus_insert() -> None:
    assert edit_counts(list("abc"), list("abc")) == {
        "hits": 3, "substitutions": 0, "deletions": 0, "insertions": 0}  # fmt: skip
    assert edit_counts(list("ab"), list("ba"))["insertions"] == 0  # two swaps, not del + ins
    assert edit_counts(list("abc"), list("ac"))["deletions"] == 1
    assert edit_counts(list("ac"), list("abc"))["insertions"] == 1
    assert edit_counts([], list("ab")) == {
        "hits": 0, "substitutions": 0, "deletions": 0, "insertions": 2}  # fmt: skip


def test_rates_are_split_into_lost_and_extra() -> None:
    script = "오늘도 연락 없네."  # 7 characters after normalization
    assert split_rates(script, "오늘도 연락 없네", "ko") == {
        "miss_rate": 0.0, "ins_rate": 0.0, "n_ref": 7}  # fmt: skip
    lost = split_rates(script, "오늘 연락 없네", "ko")
    assert (lost["miss_rate"], lost["ins_rate"]) == (pytest.approx(1 / 7), 0.0)
    extra = split_rates(script, "오늘도 연락 없네 하하", "ko")
    assert (extra["miss_rate"], extra["ins_rate"]) == (0.0, pytest.approx(2 / 7))
    assert split_rates(script, "", "ko") == {"miss_rate": 1.0, "ins_rate": 0.0, "n_ref": 7}
    assert split_rates("…", "뭔가", "ko") is None
    # Other languages count words. Two equal-cost readings here — two swapped words, or one
    # dropped and one added — and the tie goes to "swapped".
    words = split_rates("please come back home", "please come home now", "en")
    assert (words["n_ref"], words["miss_rate"], words["ins_rate"]) == (4, 0.5, 0.0)


def pool(n: int = 40, **overrides):
    rows = [
        {"script": f"문장 {i}번입니다", "transcript": f"문장 {i}번입니다", "mos": 3.0 + i * 0.01}
        for i in range(n)
    ]
    for index, row in overrides.get("rows", {}).items():
        rows[index] = {**rows[index], **row}
    return rows


def test_pass_marks_are_pool_percentiles() -> None:
    marks = quality_thresholds(pool(), language="ko")
    assert marks["transcript"] == {"miss_max": 0.0, "ins_max": 0.0, "n_pool": 40}
    assert marks["mos"]["min"] == pytest.approx(3.02, abs=0.005)  # 5th percentile of 3.00..3.39
    assert marks["mos"]["n_pool"] == 40
    # A pool that itself drops a character now and then tolerates that much.
    noisy = pool(rows={i: {"transcript": f"문장 {i}번입니"} for i in range(0, 40, 4)})
    assert quality_thresholds(noisy, language="ko")["transcript"]["miss_max"] > 0


def test_a_gate_without_enough_pool_measurements_is_absent() -> None:
    assert quality_thresholds(pool(10), language="ko") == {}
    only_mos = [{"script": "가", "transcript": None, "mos": 3.0} for _ in range(40)]
    assert set(quality_thresholds(only_mos, language="ko")) == {"mos"}
    no_mos = [{"script": "문장입니다", "transcript": "문장입니다", "mos": None} for _ in range(40)]
    assert set(quality_thresholds(no_mos, language="ko")) == {"transcript"}


def test_transcript_verdicts() -> None:
    marks = {"miss_max": 0.1, "ins_max": 0.0}
    script = "문을 닫고 네 컵은 그대로고"
    ok = judge_transcript(script, "문을 닫고, 네 컵은 그대로고.", marks, language="ko")
    assert (ok["passed"], ok["verdict"], ok["reason"]) == (True, "ok", None)
    missed = judge_transcript(script, "문을 닫고 그대로고", marks, language="ko")
    assert (missed["passed"], missed["verdict"], missed["reason"]) == (False, "garbled", "miss")
    extra = judge_transcript(script, "문을 닫고 네 컵은 그대로고 흐흐", marks, language="ko")
    assert (extra["verdict"], extra["reason"]) == ("garbled", "insertion")
    assert extra["transcript"].endswith("흐흐")
    for unmeasured in (
        judge_transcript(script, None, marks, language="ko"),
        judge_transcript(script, "뭐든", None, language="ko"),
        judge_transcript("…", "뭐든", marks, language="ko"),
    ):
        assert (unmeasured["passed"], unmeasured["verdict"]) == (True, "unmeasured")


def test_mos_verdicts() -> None:
    marks = {"min": 3.28}
    assert judge_mos(3.5, marks) == {"passed": True, "verdict": "ok", "mos": 3.5, "min": 3.28}
    assert judge_mos(3.1, marks)["verdict"] == "unnatural"
    assert judge_mos(None, marks) == {"passed": True, "verdict": "unmeasured"}
    assert judge_mos(3.5, None)["verdict"] == "unmeasured"


def test_dashes_are_word_boundaries_not_glue() -> None:
    rates = split_rates("so I stayed—because I knew", "So I stayed, because I knew.", "en")
    assert rates is not None and rates["miss_rate"] == 0 and rates["ins_rate"] == 0


def test_japanese_is_compared_by_reading_not_spelling() -> None:
    pytest.importorskip("pykakasi")
    same = split_rates("うそ、ふたりで祝杯あげようよ！", "嘘?二人で祝杯あげようよ。", "ja")
    assert same is not None and same["miss_rate"] == 0 and same["ins_rate"] == 0
    digits = split_rates("八時の電車で出ます", "8時の電車で出ます", "ja")
    assert digits is not None and digits["miss_rate"] == 0
    added = split_rates("おまえの寝顔、ずっと見てたい", "お前の寝顔をずっと見ていたい", "ja")
    assert added is not None and added["ins_rate"] > 0

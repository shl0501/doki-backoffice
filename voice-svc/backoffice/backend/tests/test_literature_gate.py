"""The literature emotion gate's arithmetic: pool statistics, control marks, one clip's verdict."""

import pytest

from app.domain.voice.literature_gate import (
    FEATURES,
    GATED_AXES,
    LITERATURE_DIRECTIONS,
    control_thresholds,
    discriminating_evidence,
    gate_record,
    judge,
    measure,
    percentile,
    pool_stats,
    pool_thresholds,
    projection,
    z_scores,
)

NEUTRAL = {"f0_mean": 37.0, "f0_range": 6.0, "alpha_ratio": -21.0, "hammarberg": 37.0,
           "hnr": 22.0, "jitter": 1.5}  # fmt: skip
# median = NEUTRAL, MAD = 1 / 1.4826 per feature, so one unit of a feature is one z.
UNIT = 1 / 1.4826
STATS = {key: {"median": value, "mad": UNIT, "n": 150} for key, value in NEUTRAL.items()}


def clip(**z: float) -> dict[str, float]:
    """A clip ``z`` robust SDs away from neutral on the named features."""

    return {key: value + z.get(key, 0.0) * UNIT * 1.4826 for key, value in NEUTRAL.items()}


def along(axis: str, size: float) -> dict[str, float]:
    return clip(**{f: sign * size for f, sign in LITERATURE_DIRECTIONS[axis].items()})


MARKS = {axis: {"projection": 0.8, "contrast": 0.2, "n_control": 100} for axis in GATED_AXES}


def test_percentile_interpolates_like_numpy() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([4, 1, 3, 2], 90) == pytest.approx(3.7)
    assert percentile([5], 90) == 5
    with pytest.raises(ValueError, match="empty"):
        percentile([], 50)


def test_pool_stats_are_median_and_mad_per_measured_feature() -> None:
    rows = [{"f0_mean": 1.0, "hnr": 10.0}, {"f0_mean": 2.0, "hnr": None}, None, {"f0_mean": 6.0}]
    stats = pool_stats(rows)
    assert stats["f0_mean"] == {"median": 2.0, "mad": 1.0, "n": 3}
    assert stats["hnr"] == {"median": 10.0, "mad": 0.0, "n": 1}
    assert "jitter" not in stats
    # A feature whose pool never moved has no scale: it drops out of z instead of dividing by 0.
    assert "hnr" not in z_scores({"f0_mean": 3.0, "hnr": 12.0}, stats)
    assert z_scores({"f0_mean": 3.0}, stats)["f0_mean"] == pytest.approx(1 / 1.4826)


def test_projection_is_the_mean_signed_z_over_the_axis_features() -> None:
    z = z_scores(clip(f0_mean=2, f0_range=1, alpha_ratio=0), STATS)
    assert projection(z, "happy") == pytest.approx(1.0)
    assert projection(z, "sad") == pytest.approx((-2 - 1 + 0 + 0 + 0) / 5)
    assert projection({}, "happy") is None
    assert projection(z, "neutral") is None


def test_a_subset_pair_is_told_apart_on_the_feature_only_one_axis_names() -> None:
    # happy's features are a subset of angry's: only HNR can separate them.
    assert set(LITERATURE_DIRECTIONS["happy"]) < set(LITERATURE_DIRECTIONS["angry"])
    rough = z_scores(clip(f0_mean=2, f0_range=2, alpha_ratio=2, hnr=-2), STATS)
    clean = z_scores(clip(f0_mean=2, f0_range=2, alpha_ratio=2, hnr=2), STATS)
    assert discriminating_evidence(rough, "angry", "happy") == pytest.approx(1.0)
    assert discriminating_evidence(rough, "happy", "angry") == pytest.approx(-1.0)
    assert discriminating_evidence(clean, "happy", "angry") == pytest.approx(1.0)
    # Unmeasured discriminating features leave nothing to compare on.
    assert discriminating_evidence({"f0_mean": 2.0}, "happy", "angry") is None


def test_sad_and_affectionate_split_on_jitter_alone() -> None:
    irregular = measure("sad", clip(f0_mean=-2, f0_range=-2, alpha_ratio=-2, jitter=2), STATS)
    regular = measure("sad", clip(f0_mean=-2, f0_range=-2, alpha_ratio=-2, jitter=-2), STATS)
    assert irregular["contrast"] > 0
    assert (regular["nearest"], regular["contrast"]) == ("affectionate", pytest.approx(-2.0))


def test_a_clip_passes_only_when_it_is_strong_and_clean() -> None:
    ok = judge("angry", along("angry", 2), STATS, MARKS)
    assert (ok["passed"], ok["verdict"], ok["reason"]) == (True, "ok", None)
    assert ok["projection"] == pytest.approx(2.0)
    assert (ok["agreed"], ok["need"]) == (4, 4)
    assert ok["cues"][0] == {"metric": "f0_mean", "delta": 2.0, "agreed": True}

    weak = judge("angry", along("angry", 0.3), STATS, MARKS)
    assert (weak["passed"], weak["verdict"], weak["reason"]) == (False, "flat", "weak")

    assert weak["clean"] is False

    # Strong on the shared high-arousal features but with a clean voice — nearer happy than
    # angry. The contrast is recorded for the reviewer and does not fail the clip.
    mixed = judge("angry", clip(f0_mean=3, f0_range=3, alpha_ratio=3, hnr=1), STATS, MARKS)
    assert mixed["projection"] >= MARKS["angry"]["projection"]
    assert mixed["contrast"] < MARKS["angry"]["contrast"]
    assert (mixed["passed"], mixed["verdict"], mixed["reason"]) == (True, "ok", None)
    assert (mixed["clean"], mixed["nearest"]) == (False, "happy")
    assert ok["clean"] is True


def test_axes_without_a_signature_or_a_reference_are_not_blocked() -> None:
    for axis in ("neutral", "no-such-axis"):
        assert judge(axis, along("sad", 2), STATS, MARKS)["verdict"] == "no-rule"
    for stats, marks in ((None, MARKS), (STATS, None), (STATS, {"happy": MARKS["happy"]})):
        verdict = judge("sad", along("sad", 2), stats, marks)
        assert (verdict["passed"], verdict["verdict"]) == (True, "unmeasured")
    assert judge("sad", None, STATS, MARKS)["verdict"] == "unmeasured"
    assert judge("sad", {}, STATS, MARKS)["verdict"] == "unmeasured"


def test_control_marks_are_the_quantile_and_skip_the_cue_s_own_axis() -> None:
    # 100 pool clips spread over projection 0.00..0.99 on happy, plus happy-cue clips far above.
    control = [(None, clip(f0_mean=i / 100, f0_range=i / 100, alpha_ratio=i / 100))
               for i in range(100)]  # fmt: skip
    own = [("happy", along("happy", 5)) for _ in range(50)]
    marks = control_thresholds(control + own, STATS)
    assert marks["happy"]["n_control"] == 100  # the happy-cue clips are not happy's controls
    assert marks["happy"]["projection"] == pytest.approx(0.891, abs=1e-3)
    # ...but they are controls for every other axis.
    assert marks["sad"]["n_control"] == 150
    assert set(marks) == set(GATED_AXES)


def test_pool_marks_are_the_quantile_of_the_pool_s_own_scores() -> None:
    # 100 neutral takes that happen to sit 0.00..0.99 toward happy: one in ten clears the mark.
    rows = [clip(f0_mean=i / 100, f0_range=i / 100, alpha_ratio=i / 100) for i in range(100)]
    marks = pool_thresholds(rows, STATS)
    assert marks["happy"] == {
        "projection": pytest.approx(0.891, abs=1e-3),
        "contrast": marks["happy"]["contrast"],
        "n_pool": 100,
    }
    cleared = [judge("happy", row, STATS, marks)["projection"] >= marks["happy"]["projection"]
               for row in rows]  # fmt: skip
    assert sum(cleared) == 10
    assert set(marks) == set(GATED_AXES)
    assert pool_thresholds([clip()] * 5 + [None] * 50, STATS) == {}


def test_an_axis_with_too_few_controls_gets_no_marks() -> None:
    few = [(None, clip()) for _ in range(5)]
    assert control_thresholds(few, STATS) == {}
    assert control_thresholds([(None, None)] * 50, STATS) == {}


def test_the_stored_record_is_the_numbers_behind_the_verdict() -> None:
    verdict = judge("sad", along("sad", 0.1), STATS, MARKS)
    assert gate_record(verdict) == {
        "kind": "literature",
        "reason": "weak",
        "clean": verdict["clean"],
        "projection": verdict["projection"],
        "contrast": verdict["contrast"],
        "nearest": verdict["nearest"],
        "t_projection": 0.8,
        "t_contrast": 0.2,
    }
    assert gate_record(judge("neutral", {}, STATS, MARKS)) is None
    assert gate_record({"passed": True, "verdict": "flat", "cues": []}) is None  # arousal gate
    assert set(FEATURES) == {f for d in LITERATURE_DIRECTIONS.values() for f in d}

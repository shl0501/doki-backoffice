"""app.ml.prosody — gate orchestration (no dependencies) and measurement parity (needs the extra).

The rules themselves live in app.domain.voice.prosody_rules and are tested there; what is asserted
here is that this module calls them rather than re-deciding, and that the measured record equals
what voice-lab/py/prosody_check.py produces for the same file.
"""

from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.prosody_rules import JUDGED_EXPECTATIONS
from app.ml import prosody
from app.ml.prosody import (
    EXTRA_FEATURE_KEYS,
    measure_contours,
    measure_contours_async,
    prosody_gate,
    prosody_gate_async,
)
from tests.ml_support import load_legacy, write_tone_wav


def contour_row(
    clip_id: str = "c1", *, contour: str = "rise", delta: float = 5.0, ok: bool = True
) -> dict[str, Any]:
    return {"id": clip_id, "ok": ok, "contour": contour, "final_delta_st": delta}


# ----- gate orchestration (no optional dependency) -----------------------------------------------


@pytest.mark.parametrize("text", ["오늘 뭐 해?", "정말...", "그냥 그래", "왜!"])
def test_unjudged_expectations_pass_without_measuring(text: str, monkeypatch: Any) -> None:
    def explode(_clips: Any) -> dict[str, Any]:
        raise AssertionError("판정 대상이 아닌 문장은 측정하지 않아야 합니다")

    monkeypatch.setattr(prosody, "measure_contours", explode)
    result = prosody_gate({"id": "c1", "wav": "c1.wav", "text": text})
    assert result["passed"] is True
    assert result["contour"] is None
    assert result["expect"] not in JUDGED_EXPECTATIONS


def test_a_hard_rise_on_a_statement_is_a_violation() -> None:
    result = prosody_gate(
        {"id": "c1", "wav": "c1.wav", "text": "이제 집에 간다."},
        contours={"c1": contour_row(delta=4.0)},
    )
    assert result == {
        "passed": False,
        "expect": "statement",
        "contour": "rise",
        "final_delta_st": 4.0,
        "verdict": "violation",
    }


def test_a_small_rise_on_a_statement_is_soft_and_still_passes() -> None:
    result = prosody_gate(
        {"id": "c1", "wav": "c1.wav", "text": "이제 집에 간다."},
        contours={"c1": contour_row(delta=3.9)},
    )
    assert (result["passed"], result["verdict"]) == (True, "soft")


def test_a_lenient_statement_tolerates_the_same_rise() -> None:
    result = prosody_gate(
        {"id": "c1", "wav": "c1.wav", "text": "비가 오네."},
        contours={"c1": contour_row(delta=3.9)},
    )
    assert (result["expect"], result["verdict"]) == ("statement-lenient", "ok")


def test_a_yes_no_question_that_falls_is_soft() -> None:
    result = prosody_gate(
        {"id": "c1", "wav": "c1.wav", "text": "지금 갈까?"},
        contours={"c1": contour_row(contour="fall", delta=-3.0)},
    )
    assert (result["passed"], result["verdict"]) == (True, "soft")


@pytest.mark.parametrize(
    "row", [None, {"id": "c1", "ok": False, "reason": "voiced frames < 10"}]
)
def test_an_unmeasurable_clip_passes_as_unmeasured(row: Any) -> None:
    contours = {} if row is None else {"c1": row}
    result = prosody_gate({"id": "c1", "wav": "c1.wav", "text": "간다."}, contours=contours)
    assert result == {
        "passed": True,
        "expect": "statement",
        "contour": None,
        "note": "unmeasured",
    }


def test_the_gate_measures_the_clip_when_no_contours_are_supplied(monkeypatch: Any) -> None:
    seen: list[Any] = []

    def fake(clips: Any) -> dict[str, Any]:
        seen.append(list(clips))
        return {"c1": contour_row(delta=9.0)}

    monkeypatch.setattr(prosody, "measure_contours", fake)
    result = prosody_gate({"id": "c1", "wav": "clip.wav", "text": "간다."})
    assert seen == [[{"id": "c1", "wav": "clip.wav"}]]
    assert result["verdict"] == "violation"


async def test_the_async_gate_runs_the_measurement_off_the_loop(monkeypatch: Any) -> None:
    monkeypatch.setattr(prosody, "measure_contours", lambda _c: {"c1": contour_row(delta=0.2)})
    result = await prosody_gate_async({"id": "c1", "wav": "clip.wav", "text": "간다."})
    assert (result["passed"], result["verdict"]) == (True, "soft")


def test_measure_contours_turns_a_bad_file_into_a_row_not_an_exception(monkeypatch: Any) -> None:
    def explode(_path: Any) -> dict[str, Any]:
        raise ValueError("깨진 파일")

    monkeypatch.setattr(prosody, "analyze", explode)
    rows = measure_contours([{"id": "a", "wav": "a.wav"}, {"id": "b", "wav": "b.wav"}])
    assert rows == {
        "a": {"ok": False, "reason": "ValueError: 깨진 파일", "id": "a"},
        "b": {"ok": False, "reason": "ValueError: 깨진 파일", "id": "b"},
    }


def test_measure_contours_of_nothing_is_empty() -> None:
    assert measure_contours([]) == {}


async def test_measure_contours_async_matches(monkeypatch: Any) -> None:
    monkeypatch.setattr(prosody, "analyze", lambda _p: {"ok": True, "contour": "flat"})
    assert await measure_contours_async([{"id": "a", "wav": "a.wav"}]) == {
        "a": {"ok": True, "contour": "flat", "id": "a"}
    }


# ----- measurement parity (needs the ml extra) ---------------------------------------------------


def legacy_prosody() -> Any:
    pytest.importorskip("numpy", reason="ml extra not installed")
    pytest.importorskip("parselmouth", reason="ml extra not installed")
    return load_legacy("prosody_check")


def test_analyze_matches_the_original_for_a_rising_tone(tmp_path: Path) -> None:
    original = legacy_prosody()
    wav = write_tone_wav(tmp_path / "rise.wav", start_hz=170.0, end_hz=260.0)
    assert prosody.analyze(wav) == original.analyze(str(wav))


def test_analyze_matches_the_original_for_a_falling_tone(tmp_path: Path) -> None:
    original = legacy_prosody()
    wav = write_tone_wav(tmp_path / "fall.wav", start_hz=260.0, end_hz=150.0)
    assert prosody.analyze(wav) == original.analyze(str(wav))


def test_analyze_reports_the_contour_fields_the_gate_reads(tmp_path: Path) -> None:
    legacy_prosody()
    wav = write_tone_wav(tmp_path / "rise.wav", start_hz=170.0, end_hz=280.0)
    record = prosody.analyze(wav)
    assert record["ok"] is True
    assert record["contour"] == "rise"
    assert record["final_delta_st"] > 1.0
    assert 0.0 <= record["voiced_ratio"] <= 1.0
    assert record["f0_median_hz"] > 0
    # Every auxiliary key is present, even when a measurement had to be skipped.
    assert set(EXTRA_FEATURE_KEYS) <= set(record)


def test_a_silent_file_is_reported_as_unmeasurable(tmp_path: Path) -> None:
    legacy_prosody()
    import wave

    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x00" * 16000)
    record = prosody.analyze(path)
    assert record["ok"] is False
    assert "voiced frames" in record["reason"]


def test_the_gate_judges_a_real_rising_statement_as_a_violation(tmp_path: Path) -> None:
    legacy_prosody()
    wav = write_tone_wav(tmp_path / "rise.wav", start_hz=150.0, end_hz=320.0)
    result = prosody_gate({"id": "c1", "wav": str(wav), "text": "이제 간다."})
    assert result["expect"] == "statement"
    assert result["contour"] == "rise"
    assert result["passed"] is (result["verdict"] != "violation")

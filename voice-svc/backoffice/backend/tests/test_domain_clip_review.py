"""Intentional change #1: applyClipDecisions validates every axis before applying anything."""

import copy
from typing import Any

import pytest

from app.domain.voice.clip_review import apply_clip_decisions
from app.domain.voice.errors import VoiceDomainError
from tests.parity.golden import decode, load


def _state() -> dict[str, Any]:
    return {
        "emotions": {
            "sad": {"tts_used": 10, "passed_clips": [{"id": "sad-s0-a0"}, {"id": "sad-s1-a0"}]},
            "happy": {"tts_used": 64, "passed_clips": [{"id": "happy-s0-a0"}]},
        },
        "review": {"stage": "clips", "pending": ["sad", "happy"]},
    }


def test_unknown_later_axis_leaves_state_untouched() -> None:
    golden = next(
        case
        for case in load("voice-lab-generation/clip-review.json")["functions"][
            "applyClipDecisions"
        ]["cases"]
        if case["name"].startswith("PARTIAL APPLY")
    )
    state, decisions = decode(golden["input"])
    before = copy.deepcopy(state)
    with pytest.raises(VoiceDomainError, match="알 수 없는 축: angry"):
        apply_clip_decisions(state, decisions, clock=lambda: "t")
    assert state == before  # JS had already written sad.review and kept state.review


def test_unknown_clip_in_later_axis_leaves_earlier_axis_untouched() -> None:
    state = _state()
    before = copy.deepcopy(state)
    decisions = {"sad": {"approved": ["sad-s0-a0"]}, "happy": {"rejected": ["ghost"]}}
    with pytest.raises(VoiceDomainError, match="happy에 없는 클립 id: ghost"):
        apply_clip_decisions(state, decisions, clock=lambda: "t")
    assert state == before


def test_bad_resample_in_later_axis_leaves_state_untouched() -> None:
    state = _state()
    before = copy.deepcopy(state)
    with pytest.raises(VoiceDomainError, match="resample"):
        apply_clip_decisions(
            state, {"sad": {"resample": 1}, "happy": {"resample": 99}}, clock=lambda: "t"
        )
    assert state == before


def test_valid_decisions_apply_every_axis_and_clear_marker() -> None:
    state = _state()
    result = apply_clip_decisions(
        state,
        {"sad": {"approved": ["sad-s0-a0"], "rejected": ["sad-s1-a0"], "resample": 2}, "happy": {}},
        per_emotion_cap=64,
        clock=lambda: "t",
    )
    assert result == {"applied": ["sad", "happy"], "warnings": []}
    assert state["emotions"]["sad"]["review"] == {
        "approved": ["sad-s0-a0"],
        "rejected": ["sad-s1-a0"],
        "extra_requested": 2,
        "decided_at": "t",
    }
    assert state["emotions"]["happy"]["review"]["extra_requested"] == 0
    assert "review" not in state

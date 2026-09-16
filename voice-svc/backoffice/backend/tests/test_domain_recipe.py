"""Intentional change #3: one recipe merge for A/B and audition; empty prosody omitted."""

from typing import Any

from app.domain.voice import recipe as recipe_module
from app.domain.voice.recipe import (
    build_audition_request,
    create_ab_tts_preparer,
    merge_tts_request,
)
from tests.parity.golden import decode, kwargs_of, load

RECIPE: dict[str, Any] = {
    "recipe_version": "2026-08-21.1",
    "endpoint": "https://api.fish.audio/v1/tts",
    "model": "s2.1-pro-free",
    "request": {"format": "mp3", "normalize": True},
    "evaluation_defaults": {"temperature": 0.3, "top_p": 0.4},
}
VOICE_SET = {
    "set": "x",
    "profiles": [
        {"id": "p", "reference_id": "r"},
        {"id": "s", "reference_id": "rs", "prosody": {"speed": 0.9}},
    ],
}


def test_ab_prepare_omits_empty_prosody() -> None:
    golden = next(
        case
        for case in load("voice-lab-evaluation/ab-tts.json")["functions"][
            "createTtsCaller.prepare"
        ]["cases"]
        if case["name"] == "recipe and profile without prosody -> prosody {}"
    )
    inp = decode(golden["input"])
    prepared = create_ab_tts_preparer(**kwargs_of(inp["options"])).prepare(**kwargs_of(inp["call"]))
    expected_payload = {k: v for k, v in golden["output"]["payload"].items() if k != "prosody"}
    expected_record = {k: v for k, v in golden["output"]["record"].items() if k != "prosody"}
    assert prepared == {"payload": expected_payload, "record": expected_record}


def test_ab_and_audition_build_the_same_body() -> None:
    preparer = create_ab_tts_preparer(recipe=RECIPE, voice_set=VOICE_SET, api_key="fake-key")
    for profile_id, prosody in (("p", None), ("s", {"speed": 0.9})):
        ab = preparer.prepare(profile_id=profile_id, text="안녕", temperature=0.3, top_p=0.4)[
            "payload"
        ]
        reference_id = next(
            p["reference_id"] for p in VOICE_SET["profiles"] if p["id"] == profile_id
        )
        audition = build_audition_request(
            recipe=RECIPE, text="안녕", reference_id=reference_id, prosody=prosody
        )
        assert ab == audition


def test_prosody_merges_key_wise_and_empty_is_dropped() -> None:
    base = {"format": "mp3", "prosody": {"speed": 1, "volume": 0}}
    assert merge_tts_request(base, text="t", prosody={"speed": 0.8})["prosody"] == {
        "speed": 0.8,
        "volume": 0,
    }
    assert "prosody" not in merge_tts_request(
        {"format": "mp3", "prosody": {}}, text="t", prosody={}
    )
    assert "prosody" not in merge_tts_request({"format": "mp3"}, text="t")


def test_both_callers_use_the_single_merge(monkeypatch: Any) -> None:
    calls: list[str] = []
    original = recipe_module.merge_tts_request

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append("merge")
        return original(*args, **kwargs)

    monkeypatch.setattr(recipe_module, "merge_tts_request", spy)
    create_ab_tts_preparer(recipe=RECIPE, voice_set=VOICE_SET, api_key="fake-key").prepare(
        profile_id="p", text="x"
    )
    build_audition_request(recipe=RECIPE, text="x", reference_id="r")
    assert calls == ["merge", "merge"]

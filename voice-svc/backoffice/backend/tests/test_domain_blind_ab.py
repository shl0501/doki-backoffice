"""Blind A/B assignment with the default cryptographically secure RNG (golden invariants)."""

from app.domain.voice.blind_ab import choose_blind_mapping, choose_blind_mappings
from tests.parity.golden import load

ALLOWED = [{"A": "baseline", "B": "routed"}, {"A": "routed", "B": "baseline"}]


def test_default_rng_only_produces_the_two_mappings() -> None:
    invariant = load("voice-lab-evaluation/ab-run.json")["functions"]["chooseBlindMapping"][
        "invariants"
    ][0]
    assert invariant["allowed_outputs"] == ALLOWED
    seen = [choose_blind_mapping() for _ in range(400)]
    assert all(mapping in ALLOWED for mapping in seen)
    # 400 fair draws producing a single outcome has probability 2^-399.
    assert {tuple(sorted(m.items())) for m in seen} == {tuple(sorted(m.items())) for m in ALLOWED}


def test_default_rng_mappings_are_numbered_and_blind() -> None:
    mappings = choose_blind_mappings(10)
    assert [m["repetition"] for m in mappings] == list(range(1, 11))
    assert all(m["A"] != m["B"] and {m["A"], m["B"]} == {"baseline", "routed"} for m in mappings)


def test_injected_rng_is_used_verbatim() -> None:
    draws = iter([1, 0, 1])
    assert [m["A"] for m in choose_blind_mappings(3, lambda: next(draws))] == [
        "routed",
        "baseline",
        "routed",
    ]

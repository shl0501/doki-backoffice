from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from relationship_quest_eval.judge_scores import (
    JudgeScoreError,
    read_observation_scores,
)

DIMENSIONS = frozenset({"persona_consistency_v2", "response_grounding_v2"})
BASE = "generate-character-dialogue"
REPAIR = "generate-character-dialogue.repair"
PROMPT_JSON = json.dumps(
    [
        {"role": "user", "content": "한서윤은 차분하다."},
        {"role": "user", "content": "장면은 카페다."},
    ],
    ensure_ascii=False,
)


def _score(
    name: str,
    value: float,
    observation_id: str,
    trace_id: str,
    reasoning: str = "LABEL: OK",
):
    return SimpleNamespace(
        name=name,
        value=value,
        comment=reasoning,
        subject=SimpleNamespace(kind="observation", id=observation_id, trace_id=trace_id),
    )


def _session_score(name: str):
    return SimpleNamespace(
        name=name, value=1.0, comment=None, subject=SimpleNamespace(kind="session", id="run-1")
    )


class FakeScores:
    def __init__(self, by_trace: dict[str, list]) -> None:
        self.by_trace = by_trace
        self.calls: list[dict] = []

    def get_many_v3(self, **kwargs):
        self.calls.append(kwargs)
        requested = (kwargs.get("trace_id") or "").split(",")
        return SimpleNamespace(data=[s for tid in requested for s in self.by_trace.get(tid, [])])


class PagedScores:
    """Mirrors scores_v3 cursor pagination: one page per call until the cursor runs out."""

    def __init__(self, pages: list[list], cursors: list) -> None:
        self.pages = pages
        self.cursors = cursors
        self.calls: list[dict] = []

    def get_many_v3(self, **kwargs):
        index = len(self.calls)
        self.calls.append(kwargs)
        data = self.pages[index] if index < len(self.pages) else []
        cursor = self.cursors[index] if index < len(self.cursors) else None
        return SimpleNamespace(data=data, meta=SimpleNamespace(cursor=cursor))


class FakeObservations:
    """Mirrors the real endpoint: name is filtered server-side and IO comes as a string."""

    def __init__(self, by_trace_and_name: dict[tuple[str, str], list]) -> None:
        self.by_trace_and_name = by_trace_and_name
        self.calls: list[dict] = []
        self.call_count: dict[tuple[str, str], int] = {}

    def get_many(self, *, trace_id: str, name: str, fields: str, limit: int, cursor=None):
        self.calls.append({"trace_id": trace_id, "name": name, "fields": fields})
        key = (trace_id, name)
        self.call_count[key] = self.call_count.get(key, 0) + 1
        rows = self.by_trace_and_name.get(key, [])
        # Support multi-page results: paginate_on marks pages with {"page": 1}, {"page": 2}
        if isinstance(rows, dict) and "paginate_on" in rows:
            pages = rows["pages"]
            call_no = self.call_count[key] - 1
            data = pages[call_no] if call_no < len(pages) else []
            next_cursor = rows["cursors"][call_no] if call_no < len(rows["cursors"]) else None
            return SimpleNamespace(data=data, meta=SimpleNamespace(cursor=next_cursor))
        return SimpleNamespace(data=rows, meta=SimpleNamespace(cursor=None))


class FakeTrace:
    def __init__(self, turn_by_trace: dict[str, int]) -> None:
        self.turn_by_trace = turn_by_trace

    def get(self, trace_id: str):
        return SimpleNamespace(metadata={"turn_no": self.turn_by_trace.get(trace_id)})


class FakeClient:
    def __init__(self, *, scores, observations, turns) -> None:
        self.scores = FakeScores(scores) if isinstance(scores, dict) else scores
        self.observations = FakeObservations(observations)
        self.api = SimpleNamespace(
            scores_v3=self.scores, observations=self.observations, trace=FakeTrace(turns)
        )


def _observation(
    observation_id: str,
    payload: str = PROMPT_JSON,
    output: object = '{"dialogue":"테스트 대사"}',
):
    # The real endpoint returns name=None when fields="core,io", which is why the reader
    # learns the name from the server-side filter instead of the payload.
    return SimpleNamespace(id=observation_id, name=None, input=payload, output=output)


def test_reads_observation_scores_and_resolves_names_turns_and_input() -> None:
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 3.0, "obs-1", "t1")]},
        observations={("t1", BASE): [_observation("obs-1")], ("t1", REPAIR): []},
        turns={"t1": 4},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert len(result) == 1
    assert result[0].observation_name == BASE
    assert result[0].turn_no == 4
    assert result[0].value == 3.0
    # Flattened message content, so a citation can be substring-checked against it.
    assert "한서윤은 차분하다." in result[0].observation_input
    assert "장면은 카페다." in result[0].observation_input
    assert result[0].observation_output == "테스트 대사"


def test_ignores_session_and_trace_scores_and_other_dimensions() -> None:
    # The runner already writes golden_* trace scores and relationship_* session scores
    # into the same run; reading them as judge verdicts would corrupt every aggregate.
    client = FakeClient(
        scores={
            "t1": [
                _score("persona_consistency_v2", 2.0, "obs-1", "t1"),
                _score("golden_outcome_match", 1.0, "obs-1", "t1"),
                _session_score("relationship_final_trust"),
            ]
        },
        observations={("t1", BASE): [_observation("obs-1")], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert [s.dimension for s in result] == ["persona_consistency_v2"]


def test_ignores_scores_on_observations_outside_the_judged_names() -> None:
    # A rule that also matched generate-final-dialogue would attach scores under the same
    # dimension name. The final line is written by a different prompt under a pinned act
    # and is deliberately out of scope, so it must not reach the aggregate.
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 1.0, "obs-final", "t1")]},
        observations={("t1", BASE): [], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    assert read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS) == ()


def test_queries_traces_not_the_session() -> None:
    client = FakeClient(
        scores={"t1": [], "t2": []},
        observations={(t, n): [] for t in ("t1", "t2") for n in (BASE, REPAIR)},
        turns={"t1": 1, "t2": 2},
    )

    read_observation_scores(client, trace_ids=["t1", "t2"], dimensions=DIMENSIONS)

    # sessionId is a subject selector in Langfuse, not a traversal: querying by session
    # returns only session-attached scores and none of these. Passing it would read zero.
    assert all("session_id" not in call for call in client.scores.calls)
    assert any("t1" in (call.get("trace_id") or "") for call in client.scores.calls)
    # IO must be requested explicitly or input comes back null and every citation check
    # would silently fail.
    assert all(call["fields"] == "core,io" for call in client.observations.calls)
    # The score query needs `details` for the same reason: without it `comment` comes back
    # null, every verdict parses as UNPARSEABLE, and the citation split reads as fabricated.
    assert all("details" in (call.get("fields") or "") for call in client.scores.calls)


def test_rejects_a_judged_observation_without_a_readable_prompt() -> None:
    # Without the prompt text, every SPEC_CITED verdict would be classified as fabricated.
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 1.0, "obs-1", "t1")]},
        observations={("t1", BASE): [_observation("obs-1", payload="")], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    with pytest.raises(JudgeScoreError) as error:
        read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert "obs-1" in str(error.value)


def test_rejects_a_judged_observation_without_a_readable_output() -> None:
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 1.0, "obs-1", "t1")]},
        observations={
            ("t1", BASE): [_observation("obs-1", output=None)],
            ("t1", REPAIR): [],
        },
        turns={"t1": 1},
    )

    with pytest.raises(JudgeScoreError, match="readable output"):
        read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)


def test_cursor_continuation_fetches_paginated_observations() -> None:
    # Cursor pagination must be exercised: if it's deleted, observations on page 2+ are lost.
    # FakeObservations returns cursor="more" on first call, None on second, with different rows.
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 3.0, "obs-2", "t1")]},
        observations={
            ("t1", BASE): {
                "paginate_on": True,
                "pages": (
                    [_observation("obs-1")],  # Page 1
                    [_observation("obs-2")],  # Page 2
                ),
                "cursors": ("more", None),  # First call returns "more", second returns None
            },
            ("t1", REPAIR): [],
        },
        turns={"t1": 4},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    # obs-2 is on page 2; without cursor loop it would never be fetched.
    assert len(result) == 1
    assert result[0].observation_id == "obs-2"


def test_turn_association_survives_a_null_subject_trace_id() -> None:
    # ScoreSubjectV3_Observation.trace_id is Optional in the SDK. When Langfuse returns it
    # null for an evaluator-created score, the "" fallback made turn_no None and
    # _dimension_verdict discards every such score: 0 coverage, all dimensions INCOMPLETE,
    # and nothing in the output says why. The loop that fetched the observation already
    # knows which trace it came from, so the association must not depend on this field.
    score = SimpleNamespace(
        name="persona_consistency_v2",
        value=1.0,
        comment="LABEL: OK",
        subject=SimpleNamespace(kind="observation", id="obs-1", trace_id=None),
    )
    client = FakeClient(
        scores={"t1": [score]},
        observations={("t1", BASE): [_observation("obs-1")], ("t1", REPAIR): []},
        turns={"t1": 4},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert [(s.trace_id, s.turn_no) for s in result] == [("t1", 4)]


def test_score_pages_beyond_the_first_are_not_dropped() -> None:
    # One batch is 50 traces x 2 dimensions, which reaches the 100-score page limit before
    # the golden_* trace scores this same query also returns are counted. Reading only the
    # first page drops the excess silently, and a dropped score is indistinguishable from an
    # unscored turn: the run degrades to INCOMPLETE and loses its 1-point entries.
    scores = PagedScores(
        pages=[
            [_score("persona_consistency_v2", 3.0, "obs-1", "t1")],
            [_score("persona_consistency_v2", 1.0, "obs-2", "t2")],
        ],
        cursors=["next-page", None],
    )
    client = FakeClient(
        scores=scores,
        observations={
            ("t1", BASE): [_observation("obs-1")],
            ("t1", REPAIR): [],
            ("t2", BASE): [_observation("obs-2")],
            ("t2", REPAIR): [],
        },
        turns={"t1": 1, "t2": 2},
    )

    result = read_observation_scores(client, trace_ids=["t1", "t2"], dimensions=DIMENSIONS)

    # obs-2 carries the only 1-point verdict and lives on page 2.
    assert sorted(s.observation_id for s in result) == ["obs-1", "obs-2"]
    assert len(scores.calls) == 2
    assert scores.calls[1]["cursor"] == "next-page"


def test_flattening_removes_json_structure() -> None:
    # Prompt flattening must extract content only; if stubbed to str(payload), raw JSON
    # keys like "role" and "content" would remain visible.
    payload = json.dumps(
        [
            {"role": "system", "content": "한서윤은 차분하다."},
            {"role": "user", "content": "뮤지컬을 좋아하나요?"},
        ],
        ensure_ascii=False,
    )
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 2.0, "obs-1", "t1")]},
        observations={("t1", BASE): [_observation("obs-1", payload=payload)], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    # Flattened result contains message content but not JSON structural keys.
    assert len(result) == 1
    assert "한서윤은 차분하다." in result[0].observation_input
    assert "뮤지컬을 좋아하나요?" in result[0].observation_input
    # If _prompt_text were stubbed to str(payload), these JSON keys would be present.
    assert '"role"' not in result[0].observation_input
    assert '"content"' not in result[0].observation_input


def test_excludes_scores_by_subject_kind_not_observation() -> None:
    # Subject kind filtering must exclude non-observation kinds; without it, a session or
    # trace score would be counted as a turn verdict if its dimension name matched.
    trace_score = SimpleNamespace(
        name="persona_consistency_v2",
        value=2.0,
        comment="LABEL: WRONG_KIND",
        subject=SimpleNamespace(
            kind="trace", id="obs-trace", trace_id="t1"
        ),  # kind="trace", not "observation"
    )
    client = FakeClient(
        scores={"t1": [trace_score]},
        observations={
            # Observation exists, but score.subject.kind="trace" (not "observation")
            ("t1", BASE): [_observation("obs-trace")],
            ("t1", REPAIR): [],
        },
        turns={"t1": 1},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    # Even though persona_consistency_v2 is in DIMENSIONS and observation exists,
    # kind mismatch excludes it.
    assert len(result) == 0

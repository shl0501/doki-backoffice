from __future__ import annotations

import json

from relationship_quest_eval.judge_report import (
    JudgeDimension,
    ScorableTurn,
    build_run_verdict,
    build_versioned_run_verdict,
    classify_reasoning,
    parse_reasoning,
    read_scorable_turns,
)
from relationship_quest_eval.judge_scores import ObservationScore

DIMS = ("persona_consistency_v2",)
BASE = "generate-character-dialogue"
REPAIR = "generate-character-dialogue.repair"


def _obs(
    turn_no,
    value,
    *,
    name=BASE,
    dimension="persona_consistency_v2",
    reasoning="LABEL: OK",
    prompt="규칙",
    output="위반",
):
    return ObservationScore(
        observation_id=f"obs-{turn_no}-{name}",
        observation_name=name,
        trace_id=f"t{turn_no}",
        turn_no=turn_no,
        dimension=dimension,
        value=value,
        reasoning=reasoning,
        observation_input=prompt,
        observation_output=output,
    )

PROMPT = '한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다.\n장면은 카페다.'


def test_parses_a_spec_cited_verdict() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 같이 뮤지컬 보러 갈래요?"'
    )

    assert parsed.label == "SPEC_CITED"
    assert parsed.spec_quote == "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."
    assert parsed.output_quote == "다음에 같이 뮤지컬 보러 갈래요?"


def test_parses_an_inferred_verdict() -> None:
    parsed = parse_reasoning(
        "LABEL: INFERRED\nBASIS: 차분한 말투라는 서술\nOUTPUT: \"대박!!! 완전 좋아요!!!\""
    )

    assert parsed.label == "INFERRED"
    assert parsed.basis == "차분한 말투라는 서술"
    assert parsed.spec_quote is None


def test_parses_ok() -> None:
    assert parse_reasoning("LABEL: OK").label == "OK"


def test_unlabelled_text_is_unparseable() -> None:
    # An unparseable verdict must not fall through to OK: that would turn a judge failure
    # into a clean bill of health, the same silent-pass error the coverage rule exists for.
    assert parse_reasoning("페르소나랑 좀 안 맞는 것 같아요").label == "UNPARSEABLE"


def test_a_cited_sentence_present_in_the_prompt_stays_spec_cited() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 봐요"'
    )

    assert (
        classify_reasoning(
            parsed,
            observation_input=PROMPT,
            observation_output="다음에 봐요",
        )
        == "SPEC_CITED"
    )


def test_a_fabricated_output_quote_is_separated() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "장면은 카페다."\nOUTPUT: "공원 좋네요"'
    )

    assert (
        classify_reasoning(
            parsed,
            observation_input=PROMPT,
            observation_output="카페가 조용하네요",
        )
        == "SPEC_CITED_INVALID"
    )


def test_a_fabricated_citation_is_separated() -> None:
    # The persona has deliberate gaps, so the judge may legitimately have no sentence to
    # cite — but then it must say INFERRED. Inventing a quote is the failure this catches.
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "한서윤은 존댓말만 쓴다."\nOUTPUT: "그래 알았어"'
    )

    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED_INVALID"


def test_inferred_is_not_substring_checked() -> None:
    parsed = parse_reasoning("LABEL: INFERRED\nBASIS: 없는 근거\nOUTPUT: \"뭐라고?\"")

    assert (
        classify_reasoning(
            parsed,
            observation_input=PROMPT,
            observation_output="뭐라고?",
        )
        == "INFERRED"
    )


def test_a_spec_with_embedded_quote_is_correctly_classified() -> None:
    # Korean reported speech like "다음에 봐요"라고 했잖아요 contains embedded quotes.
    # A true citation must be recognized even with internal quotes, not mislabeled as
    # SPEC_CITED_INVALID (which would be the silent verdict inversion this test prevents).
    prompt_with_embedded = '한서윤은 "음악"을 좋아한다.'
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "한서윤은 "음악"을 좋아한다."\nOUTPUT: "네"'
    )

    assert classify_reasoning(parsed, observation_input=prompt_with_embedded) == "SPEC_CITED"


WRAPPED_PROMPT = '한서윤은 첫 만남에서\n다음 만남을 먼저 제안하지 않는다.\n장면은 카페다.'


def test_a_citation_wrapped_across_lines_is_captured_whole() -> None:
    # A persona rule long enough to wrap is quoted with the newline inside it. Stopping the
    # capture at the line end left a half sentence with its opening quote still attached,
    # so the substring check could never succeed and a verbatim citation was filed as
    # fabrication — SPEC_CITED vs SPEC_CITED_INVALID is this feature's central call.
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서\n다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 같이 갈래요?"'
    )

    assert parsed.spec_quote == "한서윤은 첫 만남에서\n다음 만남을 먼저 제안하지 않는다."
    # The multi-line capture must still stop at OUTPUT: rather than swallowing it.
    assert parsed.output_quote == "다음에 같이 갈래요?"
    assert classify_reasoning(parsed, observation_input=WRAPPED_PROMPT) == "SPEC_CITED"


def test_a_citation_annotated_after_the_closing_quote_is_still_valid() -> None:
    # Judges routinely append a parenthetical naming the rule. The quoted sentence is what
    # gets checked, so the annotation must be dropped instead of being carried into the
    # substring comparison, which it would always break.
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "장면은 카페다." (장면 규칙)\nOUTPUT: "공원 좋네요"'
    )

    assert parsed.spec_quote == "장면은 카페다."
    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED"


def test_a_label_line_with_emphasis_or_a_trailing_note_still_parses() -> None:
    # Markdown emphasis and a trailing note are formatting, not a missing verdict. Reading
    # them as UNPARSEABLE would bury a real SPEC_CITED finding in the untrusted bucket.
    assert parse_reasoning("**LABEL: SPEC_CITED**").label == "SPEC_CITED"
    assert parse_reasoning("LABEL: SPEC_CITED (톤 이탈)").label == "SPEC_CITED"


def test_only_committed_dialogue_turns_are_scorable(tmp_path) -> None:
    # The final proposal turn has no dialogue generation and is excluded from judging, so
    # counting it would make every proposal-ending run look short of coverage.
    (tmp_path / "turn-results.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in (
                {"turnNo": 1, "route": "NORMAL_CHAT", "dialogueGeneration": {"repaired": False}},
                {"turnNo": 2, "route": "NORMAL_CHAT", "dialogueGeneration": {"repaired": True}},
                {"turnNo": 3, "route": "FINAL_PROPOSAL", "dialogueGeneration": {}},
            )
        ),
        encoding="utf-8",
    )

    turns = read_scorable_turns(tmp_path)

    assert turns == (ScorableTurn(1, False), ScorableTurn(2, True))


def test_minimum_wins_and_the_one_point_turn_is_listed() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(
            _obs(1, 3.0),
            _obs(2, 1.0, reasoning='LABEL: SPEC_CITED\nSPEC: "규칙"\nOUTPUT: "위반"'),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.minimum == 1.0
    assert dimension.status == "REGRESSION_CANDIDATE"
    assert [t["turnNo"] for t in dimension.one_point_turns] == [2]
    assert dimension.one_point_turns[0]["label"] == "SPEC_CITED"


def test_duplicate_scores_on_one_observation_keep_the_lower_value() -> None:
    # Two scores can legitimately land on one observation: the runbook anticipates a
    # corrective re-selection after a partial backfill, and the A/B plan has two evaluators
    # coexisting. Last-write-wins made the verdict depend on the order the API returned
    # them — the same pair yielded 1.0/REGRESSION_CANDIDATE one way and 3.0/OK the other,
    # which silently deletes a confirmed violation from the human review list.
    lower = _obs(1, 1.0, reasoning='LABEL: SPEC_CITED\nSPEC: "규칙"\nOUTPUT: "위반"')
    higher = _obs(1, 3.0)

    for scores in ((lower, higher), (higher, lower)):
        verdict = build_run_verdict(
            run_id="r",
            scenario_id="s",
            turns=(ScorableTurn(1, False),),
            scores=scores,
            dimensions=DIMS,
        )

        dimension = verdict.dimensions[0]
        assert dimension.minimum == 1.0
        assert dimension.status == "REGRESSION_CANDIDATE"
        assert [t["turnNo"] for t in dimension.one_point_turns] == [1]
        # One observation is still one adopted verdict; a duplicate must not inflate coverage.
        assert dimension.scored == 1


def test_a_repaired_turn_adopts_the_repair_score() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, True),),
        scores=(_obs(1, 1.0, name=BASE), _obs(1, 3.0, name=REPAIR)),
        dimensions=DIMS,
    )

    # The base observation holds the attempt that failed validation and was never shown
    # to the user; scoring it would judge text the product never produced.
    assert verdict.dimensions[0].minimum == 3.0
    assert verdict.dimensions[0].status == "OK"


def test_a_repaired_turn_without_a_repair_score_is_unscored() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, True), ScorableTurn(2, False)),
        scores=(_obs(1, 1.0, name=BASE), _obs(2, 3.0)),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    # Falling back to the base score here would silently reinstate the discarded attempt,
    # and the turn would look covered, so the coverage check could never catch it.
    assert dimension.scored == 1
    assert dimension.total == 2
    assert dimension.status == "INCOMPLETE"


def test_incomplete_never_erases_a_confirmed_violation() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(
            _obs(
                1,
                1.0,
                reasoning='LABEL: SPEC_CITED\nSPEC: "규칙"\nOUTPUT: "위반"',
            ),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.status == "INCOMPLETE"
    # INCOMPLETE withholds the "no violation found" reading only; findings survive.
    assert [t["turnNo"] for t in dimension.one_point_turns] == [1]


def test_a_run_with_no_scores_at_all_is_incomplete_not_perfect() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False),),
        scores=(),
        dimensions=DIMS,
    )

    assert verdict.dimensions[0].minimum is None
    assert verdict.dimensions[0].status == "INCOMPLETE"


def test_a_score_outside_the_declared_scale_is_bucketed_not_silently_averaged_in() -> None:
    # If the remote output definition drifts to 1-5 the judge returns 4s. Those satisfy no
    # regression rule (`value <= 1.0`) and only ever raise the minimum, so a whole run would
    # report OK on values the 1-3 anchors never defined. A value off the declared scale is
    # not a verdict this report can read, so it is withheld from the aggregate the same way
    # a missing score is, and listed like invalid_citations so it is visible rather than
    # inferred from a coverage number.
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(_obs(1, 4.0), _obs(2, 3.0)),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert [t["turnNo"] for t in dimension.out_of_range] == [1]
    assert dimension.minimum == 3.0
    assert dimension.status == "INCOMPLETE"
    assert dimension.as_dict()["outOfRange"][0]["value"] == 4.0


def test_a_fractional_score_is_unreadable_on_the_discrete_anchor_scale() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False),),
        scores=(_obs(1, 1.5),),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.status == "INCOMPLETE"
    assert dimension.minimum is None
    assert dimension.out_of_range[0]["value"] == 1.5


def test_invalid_citation_is_withheld_from_regression_and_coverage() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False),),
        scores=(
            _obs(
                1,
                1.0,
                reasoning='LABEL: SPEC_CITED\nSPEC: "없는 규칙"\nOUTPUT: "위반"',
            ),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.status == "INCOMPLETE"
    assert dimension.scored == 0
    assert dimension.one_point_turns == ()


def test_inferred_and_invalid_citations_are_collected_separately() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(
            _obs(
                1,
                2.0,
                reasoning="LABEL: INFERRED\nBASIS: 차분한 말투\nOUTPUT: \"대박!!\"",
                output="대박!!",
            ),
            _obs(
                2,
                1.0,
                reasoning='LABEL: SPEC_CITED\nSPEC: "없는 규칙"\nOUTPUT: "x"',
                prompt="다른 내용",
            ),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert [i["turnNo"] for i in dimension.inferred] == [1]
    assert [i["turnNo"] for i in dimension.invalid_citations] == [2]


def test_score_and_reasoning_label_must_agree() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(
            _obs(1, 1.0, reasoning="LABEL: OK"),
            _obs(
                2,
                3.0,
                reasoning="LABEL: INFERRED\nBASIS: 추론 근거\nOUTPUT: \"위반\"",
            ),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.status == "INCOMPLETE"
    assert dimension.scored == 0
    assert [item["basis"] for item in dimension.invalid_citations] == [
        "score_reasoning_mismatch",
        "score_reasoning_mismatch",
    ]


def test_inferred_requires_basis_and_verbatim_output() -> None:
    for reasoning, output in (
        ('LABEL: INFERRED\nOUTPUT: "위반"', "위반"),
        ('LABEL: INFERRED\nBASIS: 추론 근거\nOUTPUT: "없는 인용"', "위반"),
    ):
        verdict = build_run_verdict(
            run_id="r",
            scenario_id="s",
            turns=(ScorableTurn(1, False),),
            scores=(_obs(1, 1.0, reasoning=reasoning, output=output),),
            dimensions=DIMS,
        )

        assert verdict.dimensions[0].status == "INCOMPLETE"
        assert verdict.dimensions[0].scored == 0


def test_versioned_judge_score_maps_to_human_dimension_without_mixing_old_scores() -> None:
    new = _obs(
        1,
        1.0,
        dimension="judge_persona_consistency_v2",
        reasoning='LABEL: SPEC_CITED\nSPEC: "규칙"\nOUTPUT: "위반"',
    )
    old = _obs(1, 3.0, dimension="persona_consistency_v2")

    verdict = build_versioned_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False),),
        scores=(old, new),
        dimensions=(
            JudgeDimension(
                score_name="judge_persona_consistency_v2",
                human_dimension="persona_consistency_v2",
            ),
        ),
    )

    dimension = verdict.dimensions[0]
    assert dimension.dimension == "persona_consistency_v2"
    assert dimension.minimum == 1.0
    assert dimension.status == "REGRESSION_CANDIDATE"

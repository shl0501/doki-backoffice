from copy import deepcopy

import pytest

from relationship_quest_eval.reply_suggestions import build_report, validate_artifact


def artifact():
    return {
        "schemaVersion": "reply-suggestion-evaluation-batch-v1",
        "expectedSampleIds": ["one", "two"],
        "samples": [sample("one"), sample("two", failed=True)],
    }


def sample(identity, failed=False):
    return {
        "schemaVersion": "reply-suggestion-evaluation-v1",
        "sampleId": identity,
        "model": "gemini-3.5-flash-lite",
        "mode": "cold",
        "locale": "ko",
        "chapterMode": "CHAPTER",
        "basedOnTurnNo": 1,
        "current": {"user": "안녕", "character": "반가워요"},
        "provenance": dict(
            sourceCommit="a" * 40,
            contentRevision="c1",
            profileRevision="p1",
            modelConfigRevision="m1",
            inputDigest="b" * 64,
            startingStateDigest="c" * 64,
        ),
        "suggestionSetId": identity,
        "latencyMs": {"provider": 900, "apiReady": 1100, "visibleAfterResponse": 400},
        "usage": {},
        "result": {
            "status": "unavailable" if failed else "ready",
            "replies": [] if failed else ["그래요", "반가워요", "어떻게 지냈어요?"],
            "failureCode": "TIMEOUT" if failed else None,
        },
    }


def test_failed_samples_remain_in_denominator_and_no_human_score_is_invented():
    report = build_report(artifact())
    assert report["sampleCount"] == 2
    assert report["structuralPassRate"] == 0.5
    assert report["humanUsableSetRate"] is None
    assert report["positiveGainRate"] is None
    assert report["latencyByMode"]["cold"]["apiReadyP95Ms"] == 1100


@pytest.mark.parametrize(
    "mutation",
    [
        lambda a: a["samples"].pop(),
        lambda a: a["samples"][0]["provenance"].pop("inputDigest"),
        lambda a: a["samples"][0]["result"].update(replies=["one"]),
        lambda a: a["samples"][1].update(model="another-model"),
        lambda a: a["samples"][0]["latencyMs"].update(apiReady=float("nan")),
    ],
)
def test_invalid_or_missing_provenance_and_mixed_models_are_rejected(mutation):
    a = deepcopy(artifact())
    mutation(a)
    with pytest.raises(ValueError):
        validate_artifact(a)


def test_scores_require_three_independent_initial_states():
    a = artifact()
    s = a["samples"][0]
    s["scoreAssessments"] = [
        dict(
            candidateIndex=i,
            startingStateDigest="c" * 64,
            isolationRunId="same",
            evaluatorRevision="v1",
            gainedAffinity=1,
        )
        for i in range(3)
    ]
    with pytest.raises(ValueError, match="independent"):
        validate_artifact(a)


def test_cli_roundtrip_keeps_text_out_of_report(tmp_path, capsys):
    import json

    from relationship_quest_eval.cli import main

    records = tmp_path / "records.json"
    output = tmp_path / "report.json"
    records.write_text(json.dumps(artifact()))
    assert main(["reply-suggestions-validate", "--records", str(records)]) == 0
    assert (
        main(["reply-suggestions-report", "--records", str(records), "--output", str(output)]) == 0
    )
    assert json.loads(output.read_text())["sampleCount"] == 2
    assert "어떻게" not in output.read_text() + capsys.readouterr().out

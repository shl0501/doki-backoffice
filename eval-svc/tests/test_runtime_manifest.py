from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_eval.runtime_manifest import (
    MAX_CASES,
    MAX_GENERATION_SUBMISSIONS,
    ManifestError,
    load_runtime_manifest,
)

CHARACTER_UID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CHAPTER_UID = "22222222-2222-4222-8222-222222222222"


def _manifest(**changes: object) -> dict[str, object]:
    document: dict[str, object] = {
        "schemaVersion": "rqc-runtime-experiment-v1",
        "experimentId": "published-smoke-1",
        "datasetId": "published-dialogue",
        "datasetVersion": "2026-09-08",
        "generateOpening": False,
        "cases": [
            {
                "caseId": "first-meeting",
                "characterUid": CHARACTER_UID,
                "chapterUid": CHAPTER_UID,
                "meetingContext": "카페",
                "userDisplayName": "민지",
                "background": "cafe-day",
                "userMessages": ["안녕", "오늘 어땠어?"],
            }
        ],
    }
    document.update(changes)
    return document


def _write(path: Path, document: object) -> None:
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def test_load_manifest_preserves_order_and_computes_submission_budget(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    _write(path, _manifest(generateOpening=True))

    manifest = load_runtime_manifest(path)

    assert manifest.cases[0].user_messages == ("안녕", "오늘 어땠어?")
    assert manifest.generation_submissions == 3
    assert manifest.canonical_document["cases"][0]["meetingContext"] == "카페"
    assert len(manifest.sha256) == 64


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value.update({"history": []}), "unknown fields: history"),
        (
            lambda value: value["cases"][0].update({"model": "provider-model"}),
            "unknown fields: model",
        ),
        (
            lambda value: value["cases"][0].update({"candidatePrompt": "hidden"}),
            "unknown fields: candidatePrompt",
        ),
        (
            lambda value: value["cases"][0].update({"contentRevision": "draft"}),
            "unknown fields: contentRevision",
        ),
        (lambda value: value.update({"experimentId": ""}), "experimentId"),
        (
            lambda value: value["cases"][0].update({"characterUid": CHARACTER_UID.upper()}),
            "canonical UUID",
        ),
        (lambda value: value["cases"][0].update({"userMessages": []}), "userMessages"),
        (
            lambda value: value["cases"][0].update({"userMessages": [" "]}),
            "non-whitespace",
        ),
    ],
)
def test_manifest_rejects_unsupported_or_malformed_fields(
    tmp_path: Path, mutate, message: str
) -> None:
    path = tmp_path / "manifest.json"
    value = _manifest()
    mutate(value)
    _write(path, value)

    with pytest.raises(ManifestError, match=message):
        load_runtime_manifest(path)


def test_manifest_requires_unique_case_ids(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    first = _manifest()["cases"][0]
    _write(path, _manifest(cases=[first, {**first}]))

    with pytest.raises(ManifestError, match="duplicate caseId"):
        load_runtime_manifest(path)


def test_manifest_checks_case_and_total_submission_budgets_before_execution(
    tmp_path: Path,
) -> None:
    path = tmp_path / "manifest.json"
    case = _manifest()["cases"][0]
    cases = [
        {**case, "caseId": f"case-{index}", "userMessages": ["x"] * 6} for index in range(MAX_CASES)
    ]
    assert len(cases) * 6 > MAX_GENERATION_SUBMISSIONS
    _write(path, _manifest(cases=cases))

    with pytest.raises(ManifestError, match="generation submissions"):
        load_runtime_manifest(path)

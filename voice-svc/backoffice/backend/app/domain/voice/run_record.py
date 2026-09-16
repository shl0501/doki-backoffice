"""Run record shape: split a call into manifest entry and evidence; the Markdown summary.

Source: voice-lab/lib/run-record.mjs. Layers: docs/DB-SCHEMA.md §1.
"""

from collections.abc import Mapping
from typing import Any

from ._js import UNDEFINED, js_str, prop
from .errors import VoiceDomainError

MANIFEST_CALL_FIELDS = [
    "repetition", "letter", "condition", "line_index", "profile_id", "status", "output",
    "audio_asset_id", "error",
]  # fmt: skip


def split_call_record(repetition: Any, job: Any, outcome: Any) -> dict[str, dict[str, Any]]:
    """Manifest keys go to ``entry``; everything else (plus the three join keys) to ``evidence``."""

    if not isinstance(job, Mapping | list):
        raise VoiceDomainError("호출 기록을 가르려면 job이 필요합니다.")
    if not isinstance(outcome, Mapping | list):
        raise VoiceDomainError("호출 기록을 가르려면 outcome이 필요합니다.")
    merged: dict[str, Any] = {
        "repetition": repetition,
        "letter": prop(job, "letter"),
        "condition": prop(job, "condition"),
        "line_index": prop(job, "line_index"),
        "profile_id": prop(job, "profile_id"),
    }
    if isinstance(outcome, Mapping):
        merged.update(outcome)
    joins = (
        ("repetition", repetition),
        ("letter", prop(job, "letter")),
        ("line_index", prop(job, "line_index")),
    )
    evidence = {key: value for key, value in joins if value is not UNDEFINED}
    entry: dict[str, Any] = {}
    for key, value in merged.items():
        if value is UNDEFINED:
            continue
        if key in MANIFEST_CALL_FIELDS:
            entry[key] = value
        else:
            evidence[key] = value
    return {"entry": entry, "evidence": evidence}


def markdown_summary(report: Mapping[str, Any]) -> str:
    passed = sum(1 for item in report["results"] if prop(item, "status") == "passed")
    closing = (
        "Review `annotated-script.txt` and `classification.json` before running Fish TTS."
        if report.get("status") == "classified_only"
        else "Listen only to the anonymized A/B files and enter scores in `evaluation.csv` "
        "before opening `answer-key.json`."
    )
    return "\n".join(
        [
            "# Fish Voice Router A/B Validation",
            "",
            f"- Started: {js_str(prop(report, 'started_at'))}",
            f"- Status: {js_str(prop(report, 'status'))}",
            f"- Lines: {len(report['lines'])}",
            f"- Repetitions: {js_str(prop(report, 'repetitions'))}",
            f"- Planned Fish calls: {js_str(prop(report, 'planned_fish_calls'))}",
            f"- Successful Fish calls: {passed}",
            f"- Classifier: {js_str(prop(prop(report, 'classifier'), 'model'))}",
            "",
            closing,
            "",
        ]
    )

"""Offline validation/reporting of serialized recommendation evidence; never runs a model."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

_HEX = re.compile(r"[0-9a-f]{64}")
_PROVENANCE = (
    "sourceCommit",
    "contentRevision",
    "profileRevision",
    "modelConfigRevision",
    "inputDigest",
    "startingStateDigest",
)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _replies(values):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("ready needs three replies")
    if any(
        not _text(v)
        or len(v.strip()) > 80
        or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in v)
        for v in values
    ):
        raise ValueError("invalid reply text")
    if len({unicodedata.normalize("NFC", v.strip()) for v in values}) != 3:
        raise ValueError("duplicate replies")


def validate_artifact(artifact):
    if (
        not isinstance(artifact, dict)
        or artifact.get("schemaVersion") != "reply-suggestion-evaluation-batch-v1"
    ):
        raise ValueError("invalid evaluation batch schema")
    expected = artifact.get("expectedSampleIds")
    samples = artifact.get("samples")
    if (
        not isinstance(expected, list)
        or not expected
        or not all(_text(v) for v in expected)
        or len(set(expected)) != len(expected)
    ):
        raise ValueError("unique planned sample identities are required")
    if not isinstance(samples, list) or len(samples) != len(expected):
        raise ValueError("missing planned samples, including failures")
    if any(not isinstance(s, dict) for s in samples):
        raise ValueError("samples must be objects")
    ids = [s.get("sampleId") for s in samples]
    if any(not _text(v) for v in ids) or len(set(ids)) != len(ids) or set(ids) != set(expected):
        raise ValueError("sample identities differ from plan")
    models = set()
    for sample in samples:
        if sample.get("schemaVersion") != "reply-suggestion-evaluation-v1":
            raise ValueError("invalid sample schema")
        if (
            sample.get("locale") != "ko"
            or sample.get("mode") not in {"cold", "prefetch"}
            or sample.get("chapterMode") not in {"CHAPTER", "FREE_CHAT"}
        ):
            raise ValueError("invalid locale or measurement mode")
        turn = sample.get("basedOnTurnNo")
        if type(turn) is not int or not 0 <= turn <= 2**31 - 1:
            raise ValueError("invalid basis turn")
        provenance = sample.get("provenance", {})
        if not isinstance(provenance, dict) or any(
            not _text(provenance.get(k)) for k in _PROVENANCE
        ):
            raise ValueError("missing provenance")
        for key in ("inputDigest", "startingStateDigest"):
            if not _HEX.fullmatch(provenance[key]):
                raise ValueError("invalid input/state digest")
        current = sample.get("current", {})
        if (
            not isinstance(current, dict)
            or not _text(current.get("character"))
            or (turn > 0 and not _text(current.get("user")))
        ):
            raise ValueError("missing canonical response input")
        if not _text(sample.get("model")):
            raise ValueError("missing model")
        models.add((sample["model"], provenance["modelConfigRevision"]))
        if not isinstance(sample.get("usage"), dict):
            raise ValueError("usage object required")
        latency = sample.get("latencyMs")
        if not isinstance(latency, dict) or set(latency) != {
            "provider",
            "apiReady",
            "visibleAfterResponse",
        }:
            raise ValueError("latency intervals required")
        for v in latency.values():
            if v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v < 0):
                raise ValueError("invalid latency")
        result = sample.get("result", {})
        if result.get("status") == "ready":
            _replies(result.get("replies"))
            if not _text(sample.get("suggestionSetId")) or result.get("failureCode") is not None:
                raise ValueError("invalid ready result identity")
        elif result.get("status") == "unavailable":
            if result.get("replies") != [] or not _text(result.get("failureCode")):
                raise ValueError("failure record must preserve its reason")
        else:
            raise ValueError("evaluation requires terminal results")
        human = sample.get("humanReview")
        if human is not None:
            if (
                not isinstance(human, dict)
                or not all(
                    _text(human.get(k)) for k in ("reviewerId", "rubricRevision", "recordedAt")
                )
                or type(human.get("usableSet")) is not bool
            ):
                raise ValueError("human review provenance required")
        if human is not None and human["usableSet"] and result["status"] != "ready":
            raise ValueError("an unavailable set cannot be usable")
        assessments = sample.get("scoreAssessments")
        if assessments is not None:
            if (
                result["status"] != "ready"
                or sample["chapterMode"] != "CHAPTER"
                or not isinstance(assessments, list)
                or len(assessments) != 3
            ):
                raise ValueError("all three candidates need independent assessments")
            if any(not isinstance(a, dict) for a in assessments):
                raise ValueError("invalid assessment")
            if {a.get("candidateIndex") for a in assessments} != {0, 1, 2} or len(
                {a.get("isolationRunId") for a in assessments}
            ) != 3:
                raise ValueError("independent candidate runs required")
            for a in assessments:
                if (
                    a.get("startingStateDigest") != provenance["startingStateDigest"]
                    or not _text(a.get("isolationRunId"))
                    or not _text(a.get("evaluatorRevision"))
                    or type(a.get("gainedAffinity")) is not int
                ):
                    raise ValueError("independent identical starting-state evidence required")
    if len(models) != 1:
        raise ValueError("mixed model configurations must use separate reports")
    return samples


def _p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1] if values else None


def build_report(artifact):
    samples = validate_artifact(artifact)
    ready = [s for s in samples if s["result"]["status"] == "ready"]
    reviewed = [s for s in samples if s.get("humanReview") is not None]
    assessed = [a for s in samples for a in s.get("scoreAssessments", [])]
    gated = [s for s in samples if s["chapterMode"] == "CHAPTER"]
    latency = {}
    for mode in ("cold", "prefetch"):
        subset = [s for s in samples if s["mode"] == mode]
        intervals = {
            key: [s["latencyMs"][key] for s in subset if s["latencyMs"][key] is not None]
            for key in ("provider", "apiReady", "visibleAfterResponse")
        }
        latency[mode] = {
            "sampleCount": len(subset),
            **{key + "P95Ms": _p95(v) for key, v in intervals.items()},
            "measuredCounts": {key: len(v) for key, v in intervals.items()},
        }
    return {
        "schemaVersion": "reply-suggestion-report-v1",
        "sampleCount": len(samples),
        "model": samples[0]["model"],
        "structuralPassRate": len(ready) / len(samples),
        "humanReviewedCount": len(reviewed),
        "humanUsableSetRate": sum(s["humanReview"]["usableSet"] for s in reviewed) / len(samples)
        if reviewed
        else None,
        "assessedCandidateCount": len(assessed),
        "expectedGatedCandidateCount": len(gated) * 3,
        "positiveGainRate": sum(a["gainedAffinity"] > 0 for a in assessed) / (len(gated) * 3)
        if assessed
        else None,
        "failures": dict(
            Counter(s["result"]["failureCode"] for s in samples if s["result"]["status"] != "ready")
        ),
        "latencyByMode": latency,
        "targets": {
            "structuralPassRate": 0.99,
            "humanUsableSetRate": 0.95,
            "positiveGainRate": 0.9,
            "coldApiReadyP95Ms": 1500,
        },
        "qualification": (
            "목표는 실측 결과와 별개다. "
            "사람 검토·독립 상태 평가가 없으면 품질 통과를 주장하지 않는다."
        ),
    }

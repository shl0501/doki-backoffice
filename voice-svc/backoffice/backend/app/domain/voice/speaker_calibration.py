"""Speaker calibration: same/diff pair construction, artifact validation, state conversion.

Source: voice-lab/lib/speaker-calibration.mjs. Artifact contract: calibration.md §9.
"""

import math
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from ._js import UNDEFINED, is_finite, is_number, js_str, prop, strict_equal, truthy
from .errors import VoiceDomainError
from .thresholds import mulberry32

CALIBRATION_EMBEDDING_MODEL = "speechbrain/spkrec-ecapa-voxceleb"
CALIBRATION_ARTIFACT_VERSION = 1


def build_calibration_pairs(
    *,
    clips: Iterable[Mapping[str, Any]],
    prepared_ids: Collection[str],
    seed: Any,
    diff_pair_count: int,
) -> dict[str, Any]:
    """All same-voice combinations plus up to ``diff_pair_count`` seeded cross-voice pairs."""

    by_voice: dict[Any, list[str]] = {}
    for clip in clips:
        if clip["id"] not in prepared_ids:
            continue
        by_voice.setdefault(clip["voiceIndex"], []).append(clip["id"])
    pairs: list[dict[str, Any]] = []
    for ids in by_voice.values():
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.append({"a": ids[i], "b": ids[j], "label": "same"})
    same_count = len(pairs)
    random = mulberry32(seed)
    voices = list(by_voice)

    def pick(items: list[Any]) -> Any:
        # JS reads `undefined` from an empty array instead of failing.
        index = math.floor(random() * len(items))
        return items[index] if items else UNDEFINED

    diff_count = 0
    guard = 0
    while diff_count < diff_pair_count and guard < diff_pair_count * 20:
        guard += 1
        va = pick(voices)
        vb = pick(voices)
        if strict_equal(va, vb):
            continue
        a = pick(by_voice[va])
        b = pick(by_voice[vb])
        pairs.append({"a": a, "b": b, "label": "diff"})
        diff_count += 1
    return {"pairs": pairs, "sameCount": same_count, "diffCount": diff_count}


def validate_calibration_artifact(artifact: Any, config: Mapping[str, Any]) -> Any:
    """Shape and metadata check. Returns the artifact itself or raises listing every mismatch."""

    if not isinstance(artifact, Mapping | list):
        raise VoiceDomainError("보정 아티팩트가 객체가 아닙니다.")
    version = prop(artifact, "version")
    if not (is_number(version) and version == CALIBRATION_ARTIFACT_VERSION):
        raise VoiceDomainError(
            f"보정 아티팩트 version이 {CALIBRATION_ARTIFACT_VERSION}이 아닙니다: {js_str(version)}"
        )
    for name in ("t_op", "eer", "auc", "threshold_eer"):
        if not is_finite(prop(artifact, name)):
            raise VoiceDomainError(f"보정 아티팩트에 {name}가 없거나 숫자가 아닙니다.")
    for bucket in ("same", "diff"):
        cell = prop(artifact, bucket)
        if not is_finite(prop(cell, "mean")) or not is_finite(prop(cell, "std")):
            raise VoiceDomainError(
                f"보정 아티팩트 {bucket}.mean/std가 필요합니다 — 재앵커링이 직접 참조합니다."
            )
    meta = prop(artifact, "meta")
    if not truthy(prop(meta, "embedding")):
        raise VoiceDomainError("보정 아티팩트 meta.embedding(임베딩 모델 식별자)이 필요합니다.")

    cal = config["calibration"]
    search, params = prop(meta, "search"), prop(meta, "params")
    mismatches = []
    embedding = prop(meta, "embedding")
    if not strict_equal(embedding, CALIBRATION_EMBEDDING_MODEL):
        mismatches.append(f"임베딩 모델 {js_str(embedding)} ≠ {CALIBRATION_EMBEDDING_MODEL}")
    checks = (
        ("언어", prop(search, "language"), prop(cal, "language")),
        ("sort_by", prop(search, "sort_by"), prop(cal, "sort_by")),
        ("margin", prop(params, "margin"), prop(cal, "margin")),
        ("sigma_mult", prop(params, "sigma_mult"), prop(cal, "sigma_mult")),
    )
    for label, actual, wanted in checks:
        if not strict_equal(actual, wanted):
            mismatches.append(f"{label} {js_str(actual)} ≠ config {js_str(wanted)}")
    if mismatches:
        raise VoiceDomainError(
            "보정 아티팩트가 현재 설정과 다른 조건으로 생성되었습니다 — 차단합니다:\n  "
            + "\n  ".join(mismatches)
            + "\n아티팩트를 다시 생성(tools/build-speaker-calibration.mjs)하거나 config를 맞추세요."
        )
    return artifact


def calibration_state_from_artifact(artifact: Mapping[str, Any], *, path: str) -> dict[str, Any]:
    """Artifact -> ``state.calibration`` with every field re-anchoring and reports read."""

    voices = prop(prop(artifact, "meta"), "voices")
    generated_at = prop(artifact, "generated_at")
    return {
        "voices": [] if voices in (None, UNDEFINED) else voices,
        "eer": prop(artifact, "eer"),
        "auc": prop(artifact, "auc"),
        "threshold_eer": prop(artifact, "threshold_eer"),
        "same": prop(artifact, "same"),
        "diff": prop(artifact, "diff"),
        "t_op": prop(artifact, "t_op"),
        "skipped_clips": [],
        "artifact": {
            "path": path,
            "version": prop(artifact, "version"),
            "generated_at": None if generated_at in (None, UNDEFINED) else generated_at,
        },
    }

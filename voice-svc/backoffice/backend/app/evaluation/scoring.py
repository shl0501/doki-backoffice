"""``score-speaker`` and ``score-prosody`` — retroactive scoring of a recorded A/B run.

Ports of ``voice-lab/tools/score-router-run.mjs`` and ``voice-lab/tools/score-prosody-run.mjs``.

Three deliberate differences from the JS:

1. **No default speaker profile.** ``score-router-run.mjs`` defaulted to
   ``voice-lab/runs/eval-20260807-014918/base-centroid/base-centroid.json``, a path that does
   not exist in this repository, so every run without ``--profile`` died on a missing file. A
   profile source is now required: ``--profile=<centroid.json>`` (an explicit file) or
   ``--profile-run=<pipeline run id>`` (that run's ``base-centroid/base-centroid.json`` under
   the work root). The ledger stores no centroid, so ``--voice-id`` alone cannot supply one.
2. **In-process ML.** ``app.ml.speaker_embed``/``app.ml.prosody`` replace the venv subprocess
   and the jsonl round trip; ``app.media.ffmpeg`` replaces ``ffmpeg-client.mjs``.
3. **The run is restored from the repositories**, not from ``GET /runs/:id/export``.

Everything else is unchanged: the clip ids (``<letter>-r<rep>-l<line>``), the grouping keys, the
report files in the run directory, and the rows written to ``run_speaker_scores`` /
``run_prosody_segments``.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice._js import to_fixed, to_fixed_number
from app.domain.voice.prosody_rules import (
    JUDGED_EXPECTATIONS,
    expectation_for_text,
    judge_contour,
)
from app.evaluation.run_restore import materialize_run_dir

MIN_CLIP_SECONDS = 1.5
CENTROID_FILE = Path("base-centroid") / "base-centroid.json"
PROFILE_REQUIRED = (
    "화자 기준 프로필이 필요합니다 — --profile=<centroid.json> 또는 "
    "--profile-run=<생성 런 id> 를 주세요 (원장에는 centroid가 없습니다)."
)
NO_PASSED_SEGMENTS = "manifest에 통과한 세그먼트가 없습니다."
NO_RUNS = "분석할 런이 없습니다."


@dataclass
class ScoringDeps:
    """Repositories, object store, encoder and the ML ports the scoring commands use."""

    runs: Any = None
    objects: Any = None
    media: Any = None
    speaker: Any = None
    prosody: Any = None
    voice_svc: Any = None
    work_root: Path = field(default_factory=lambda: Path.cwd() / ".voice-work")
    out: TextIO | None = None

    def say(self, message: Any) -> None:
        if self.out is not None:
            print(message, file=self.out, flush=True)


def clip_id(entry: Mapping[str, Any]) -> str:
    return f"{entry['letter']}-r{entry['repetition']}-l{int(entry['line_index']):03d}"


def segment_mp3(run_dir: Path, entry: Mapping[str, Any]) -> Path:
    """Rebuilt from the run fields, never from a recorded absolute path."""

    return (
        run_dir
        / "segments"
        / str(entry["letter"])
        / f"{int(entry['repetition']):02d}"
        / f"line-{int(entry['line_index']) + 1:03d}.mp3"
    )


def load_manifest(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))


def passed_segments(manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        entry for entry in (manifest.get("results") or []) if entry.get("status") == "passed"
    ]


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )


def resolve_profile_path(
    *, profile: Any = None, profile_run: Any = None, work_root: Path
) -> Path:
    if profile:
        return Path(str(profile)).resolve()
    if profile_run:
        return (work_root / "runs" / str(profile_run) / CENTROID_FILE).resolve()
    raise ValueError(PROFILE_REQUIRED)


# ---------------------------------------------------------------------------------------------
# score-speaker
# ---------------------------------------------------------------------------------------------


def summarize(groups: Mapping[str, Sequence[float]]) -> dict[str, dict[str, Any]]:
    return {
        key: {
            "count": len(values),
            "mean": to_fixed_number(sum(values) / len(values), 4),
            "min": to_fixed_number(min(values), 4),
        }
        for key, values in groups.items()
    }


def speaker_report_markdown(
    manifest: Mapping[str, Any],
    profile_path: Path,
    summary: Mapping[str, Mapping[str, Any]],
    prepared: Sequence[Any],
    skipped: Sequence[Any],
) -> str:
    label = str(manifest.get("profile_file") or "").replace("\\", "/").rsplit("/", 1)[-1]
    rows = sorted(summary.items())
    return "\n".join(
        [
            f"# 라우터 런 화자 점수 ({label})",
            "",
            f"- 기준 프로필: {profile_path}",
            f"- 세그먼트 {len(prepared)}개 채점 ({len(skipped)}개 길이 미달 제외)",
            "",
            "| 그룹 | n | mean | min |",
            "|---|---|---|---|",
            *[
                f"| {key} | {stat['count']} | {to_fixed(stat['mean'], 4)} | "
                f"{to_fixed(stat['min'], 4)} |"
                for key, stat in rows
            ],
            "",
        ]
    )


async def score_speaker(
    run_id: str,
    *,
    deps: ScoringDeps,
    profile: Any = None,
    profile_run: Any = None,
) -> dict[str, Any]:
    profile_path = resolve_profile_path(
        profile=profile, profile_run=profile_run, work_root=deps.work_root
    )
    source = await materialize_run_dir(
        run_id,
        runs=deps.runs,
        objects=deps.objects,
        work_root=deps.work_root,
        voice_svc=deps.voice_svc,
    )
    run_dir = Path(source["run_dir"])
    manifest = load_manifest(run_dir)
    segments = passed_segments(manifest)
    if not segments:
        raise ValueError(NO_PASSED_SEGMENTS)

    work_dir = run_dir / "speaker-scores"
    work_dir.mkdir(parents=True, exist_ok=True)
    clips = [
        {
            "id": clip_id(entry),
            "source": str(segment_mp3(run_dir, entry)),
            "condition": entry.get("condition"),
            "profile_id": entry.get("profile_id"),
        }
        for entry in segments
    ]
    converted = await deps.media.prepare_for_embedding(
        clips, str(work_dir / "wav"), min_seconds=MIN_CLIP_SECONDS
    )
    prepared, skipped = converted["prepared"], converted["skipped"]
    embeddings = await deps.speaker.embed(prepared)
    profile_doc = json.loads(profile_path.read_text(encoding="utf-8"))
    scored = deps.speaker.score_against_profile(embeddings, profile_doc)
    scores = scored["scores"]

    by_id = {clip["id"]: clip for clip in clips}
    groups: dict[str, list[float]] = {}
    for identifier, cosine in scores.items():
        clip = by_id[identifier]
        for key in (
            f"condition:{clip['condition']}",
            f"profile:{clip['profile_id']}",
            f"both:{clip['condition']}/{clip['profile_id']}",
        ):
            groups.setdefault(key, []).append(cosine)
    summary = summarize(groups)

    report = {
        "run_dir": str(run_dir),
        "profile": str(profile_path),
        "skipped": skipped,
        "scores": scores,
        "summary": summary,
    }
    write_json(work_dir / "speaker-score-report.json", report)
    markdown = speaker_report_markdown(manifest, profile_path, summary, prepared, skipped)
    (work_dir / "speaker-score-report.md").write_text(markdown, encoding="utf-8")

    if source["engine"] == "pg":
        await deps.runs.save_speaker_scores(run_id, scores, str(profile_path))
        deps.say(f"DB 기록: run_speaker_scores {len(scores)}행 (run {run_id})")
    deps.say(markdown)
    return report


# ---------------------------------------------------------------------------------------------
# score-prosody
# ---------------------------------------------------------------------------------------------


async def _collect_segments(
    run_id: str, run_dir: Path, work_dir: Path, deps: ScoringDeps
) -> list[dict[str, Any]]:
    manifest = load_manifest(run_dir)
    line_text = {line["index"]: line.get("text", "") for line in manifest.get("lines") or []}
    segments = []
    for entry in passed_segments(manifest):
        identifier = clip_id(entry)
        text = line_text.get(entry["line_index"], "")
        scored_wav = run_dir / "speaker-scores" / "wav" / f"{identifier}.wav"
        if scored_wav.is_file():
            wav = scored_wav
        else:
            wav = work_dir / "wav" / f"{run_id}-{identifier}.wav"
            await deps.media.to_wav_16k_mono(str(segment_mp3(run_dir, entry)), str(wav))
        segments.append(
            {
                "key": f"{run_id}/{identifier}",
                "run": run_id,
                "id": identifier,
                "line_index": entry["line_index"],
                "condition": entry.get("condition"),
                "profile_id": entry.get("profile_id"),
                "expect": expectation_for_text(text),
                "wav": str(wav),
                "text": text,
            }
        )
    return segments


def _rule_based(segments: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for seg in segments:
        if not seg["contour"] or seg["expect"] not in JUDGED_EXPECTATIONS:
            continue
        key = "baseline(중립)" if seg["condition"] == "baseline" else f"routed/{seg['profile_id']}"
        group = groups.setdefault(key, {"n": 0, "violation": 0, "soft": 0, "samples": []})
        group["n"] += 1
        if seg["verdict"] == "violation":
            group["violation"] += 1
            if len(group["samples"]) < 5:
                group["samples"].append(
                    f"{seg['key']} \"{seg['text'][:24]}…\" {seg['expect']}→{seg['contour']} "
                    f"(Δ{seg['final_delta_st']}st)"
                )
        if seg["verdict"] == "soft":
            group["soft"] += 1
    return {
        key: {
            "n": group["n"],
            "violation": group["violation"],
            "soft": group["soft"],
            "violation_rate": to_fixed_number(group["violation"] / group["n"], 3),
            "samples": group["samples"],
        }
        for key, group in groups.items()
    }


def _paired(segments: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    by_line = {f"{seg['run']}:{seg['line_index']}:{seg['condition']}": seg for seg in segments}
    paired: dict[str, dict[str, Any]] = {}
    for seg in segments:
        if seg["condition"] != "routed" or seg["expect"] not in JUDGED_EXPECTATIONS:
            continue
        base = by_line.get(f"{seg['run']}:{seg['line_index']}:baseline")
        if not base or not base["contour"] or not seg["contour"]:
            continue
        pair = paired.setdefault(
            seg["profile_id"], {"n": 0, "routed_only_violation": 0, "samples": []}
        )
        pair["n"] += 1
        if seg["verdict"] == "violation" and base["verdict"] != "violation":
            pair["routed_only_violation"] += 1
            if len(pair["samples"]) < 5:
                pair["samples"].append(
                    f"{seg['key']} \"{seg['text'][:24]}…\" "
                    f"base={base['contour']}/routed={seg['contour']}"
                )
    return {
        key: {
            "n": pair["n"],
            "routed_only_violation": pair["routed_only_violation"],
            "rate": to_fixed_number(pair["routed_only_violation"] / max(1, pair["n"]), 3),
            "samples": pair["samples"],
        }
        for key, pair in paired.items()
    }


def prosody_report_markdown(report: Mapping[str, Any]) -> str:
    rule_rows = sorted(
        report["rule_based"].items(), key=lambda item: item[1]["violation_rate"], reverse=True
    )
    paired_rows = sorted(report["paired"].items(), key=lambda item: item[1]["rate"], reverse=True)
    samples = []
    for key, group in report["rule_based"].items():
        if group["samples"]:
            samples += [f"**{key}**", *[f"- {sample}" for sample in group["samples"]], ""]
    return "\n".join(
        [
            f"# 문미 억양 위반 리포트 ({len(report['runs'])}개 런, "
            f"세그먼트 {report['segment_count']})",
            "",
            "규칙: 판정의문문(?)=상승 기대, 평서문(.)=하강 기대. "
            "의문사 의문문/말줄임/느낌표는 판정 제외.",
            "",
            "## A. 규칙 위반율 (그룹별)",
            "",
            "| 그룹 | 판정 대상 n | 위반 | soft(평탄) | 위반율 |",
            "|---|---|---|---|---|",
            *[
                f"| {key} | {group['n']} | {group['violation']} | {group['soft']} | "
                f"{to_fixed(group['violation_rate'] * 100, 1)}% |"
                for key, group in rule_rows
            ],
            "",
            "## B. 짝 비교 — baseline은 정상인데 routed만 위반 (프로필 고질 결함 증거)",
            "",
            "| 프로필 | 짝 n | routed만 위반 | 비율 |",
            "|---|---|---|---|",
            *[
                f"| {key} | {pair['n']} | {pair['routed_only_violation']} | "
                f"{to_fixed(pair['rate'] * 100, 1)}% |"
                for key, pair in paired_rows
            ],
            "",
            "## 위반 사례 (그룹별 최대 5개)",
            "",
            *samples,
        ]
    )


async def score_prosody(
    run_ids: Sequence[str], *, deps: ScoringDeps, out_dir: Any = None
) -> dict[str, Any]:
    ids = [str(value).strip() for value in run_ids if str(value).strip()]
    if not ids:
        raise ValueError(NO_RUNS)
    work_dir = (
        Path(str(out_dir)).resolve()
        if out_dir
        else deps.work_root / "runs" / f"prosody-{ids[0]}"
    )
    work_dir.mkdir(parents=True, exist_ok=True)

    segments: list[dict[str, Any]] = []
    engines: dict[str, Any] = {}
    for run_id in ids:
        source = await materialize_run_dir(
            run_id,
            runs=deps.runs,
            objects=deps.objects,
            work_root=deps.work_root,
            voice_svc=deps.voice_svc,
        )
        engines[run_id] = source["engine"]
        segments += await _collect_segments(run_id, Path(source["run_dir"]), work_dir, deps)

    contours = await deps.prosody.measure_contours(
        [{"id": seg["key"], "wav": seg["wav"]} for seg in segments]
    )
    for seg in segments:
        row = contours.get(seg["key"]) or {}
        ok = bool(row.get("ok"))
        seg["contour"] = row.get("contour") if ok else None
        seg["final_delta_st"] = row.get("final_delta_st") if ok else None
        seg["verdict"] = (
            judge_contour(seg["expect"], seg["contour"], seg["final_delta_st"])
            if seg["contour"]
            else "unmeasured"
        )

    report = {
        "runs": ids,
        "segment_count": len(segments),
        "thresholds": {
            "rise": "+1.0st",
            "fall": "-1.0st",
            "region": "문미 0.18s vs 직전 0.30s",
        },
        "rule_based": _rule_based(segments),
        "paired": _paired(segments),
        "segments": [
            {key: value for key, value in seg.items() if key != "wav"} for seg in segments
        ],
    }
    write_json(work_dir / "prosody-report.json", report)

    for run_id in ids:
        if engines.get(run_id) != "pg":
            continue
        rows = [
            {
                "id": seg["id"],
                "expect": seg["expect"],
                "contour": seg["contour"],
                "verdict": seg["verdict"],
                "delta_st": seg["final_delta_st"],
            }
            for seg in segments
            if seg["run"] == run_id
        ]
        await deps.runs.save_prosody_segments(run_id, rows)
        deps.say(f"DB 기록: run_prosody_segments {len(rows)}행 (run {run_id})")

    markdown = prosody_report_markdown(report)
    (work_dir / "prosody-report.md").write_text(markdown, encoding="utf-8")
    deps.say(markdown)
    return report

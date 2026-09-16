"""``battery`` — several scripted A/B runs, scored and rolled up onto the registry.

Port of ``voice-lab/evaluation/eval-battery.mjs``. The JS spawned three child ``node``
processes per brief (``run-ab-batch``, ``score-router-run``, ``score-prosody-run``) and scraped
the run id out of stdout. Here the three are **in-process function calls**, so the run id is a
return value and a failure is an exception instead of a non-zero exit code.

The other changes follow from Task 6's scope: the target voice is ``--voice-id=<uuid>`` (its
published profiles come from the ledger, not from the product API's ``sets[]``), and the
``battery`` field is written through :class:`~app.generation.registry_store.LedgerRegistryStore`,
which PATCHes the ledger rows. The aggregation itself — per profile speaker mean/min, judged
prosody segments, violations, paired defects and up to five samples — is unchanged.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice._js import to_fixed_number
from app.domain.voice.prosody_rules import JUDGED_EXPECTATIONS
from app.domain.voice.registry import update_battery
from app.domain.voice.runtime_utils import format_run_id
from app.evaluation.ab_batch import AbBatchDeps, run_ab_batch
from app.evaluation.scoring import ScoringDeps, clip_id, load_manifest, score_prosody, score_speaker
from app.evaluation.voice_snapshot import load_voice_profile_snapshot

# ruff: noqa: E501  (the scenario briefs are single Korean sentences, kept verbatim)
DEFAULT_BRIEFS = [
    "연락 두절 오해로 다툰 연인이 밤 통화로 서운함을 쏟아내다 화해하는 장면",
    "합격 소식을 듣고 연인과 함께 환호하며 축하 파티를 계획하는 들뜬 저녁 장면",
    "야근에 지친 연인을 다정하게 위로하고 재워주는 늦은 밤 통화 장면",
    "건강검진 결과를 기다리며 불안해하는 연인을 안심시키다 함께 걱정도 나누는 장면",
    "첫 동거를 앞두고 설렘과 긴장, 사소한 걱정과 애정이 뒤섞인 이사 전날 대화 장면",
    "질투 섞인 오해로 토라진 연인을 달래다가 장난스럽게 화해하는 장면",
    "약속에 늦은 연인을 기다리다 걱정이 원망으로, 다시 안도로 바뀌는 카페 장면",
    "연인의 실직 소식을 듣고 함께 속상해하다 담담하게 앞날을 응원하는 장면",
    "깜짝 여행 티켓을 내밀며 신나서 일정을 쏟아내는 주말 아침 장면",
    "오래된 사진첩을 함께 넘기며 그리움과 애틋함, 웃음이 오가는 밤 장면",
    "사소한 말실수로 서운해진 연인에게 사과하고 다정하게 풀어주는 장면",
    "천둥 치는 밤 무서워하는 연인을 안심시키며 곁을 지키는 장면",
    "학교 축제 준비로 방과 후 교실에 남은 두 사람이 설렘과 장난, 사소한 실수의 당황을 주고받는 장면",
    "시험 결과가 나온 날 속상해하는 짝꿍을 위로하다 하굣길에 진심을 고백하게 되는 장면",
    "일이 연달아 꼬인 하루에 잔뜩 투덜대던 연인이, 짧은 만남 뒤 헤어지기 아쉬워하며 다음을 약속하는 저녁 장면",
]

BATCH_TEMPERATURE = "0.3"
BATCH_TOP_P = "0.4"


@dataclass
class BatteryDeps:
    """The two command surfaces plus the registry. The three calls are injectable for tests."""

    ab: AbBatchDeps = field(default_factory=AbBatchDeps)
    scoring: ScoringDeps = field(default_factory=ScoringDeps)
    ledger: Any = None
    registry: Any = None
    work_root: Path = field(default_factory=lambda: Path.cwd() / ".voice-work")
    run_batch: Callable[..., Any] = run_ab_batch
    score_speaker_fn: Callable[..., Any] = score_speaker
    score_prosody_fn: Callable[..., Any] = score_prosody
    out: TextIO | None = None

    def say(self, message: Any) -> None:
        if self.out is not None:
            print(message, file=self.out, flush=True)


def select_briefs(raw: Any) -> list[str]:
    if raw in (None, "", False):
        return list(DEFAULT_BRIEFS)
    indices = [int(str(value).strip()) for value in str(raw).split(",") if str(value).strip()]
    chosen = []
    for index in indices:
        if index < 0 or index >= len(DEFAULT_BRIEFS):
            raise ValueError(f"브리프 인덱스 범위 밖: {index}")
        chosen.append(DEFAULT_BRIEFS[index])
    return chosen


def _stats() -> dict[str, Any]:
    return {
        "cosines": [],
        "judged": 0,
        "violations": 0,
        "paired_defects": 0,
        "violation_samples": [],
    }


def aggregate(runs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per profile (``baseline`` for the neutral condition) speaker and prosody statistics."""

    profiles: dict[str, dict[str, Any]] = {}
    for run in runs:
        meta = run["segment_meta"]
        for identifier, cosine in run["speaker_scores"].items():
            entry = meta.get(identifier)
            if entry is None:
                continue
            key = "baseline" if entry["condition"] == "baseline" else entry["profile_id"]
            profiles.setdefault(key, _stats())["cosines"].append(cosine)
        segments = run["prosody_segments"]
        by_line = {
            f"{seg['run']}:{seg['line_index']}:{seg['condition']}": seg for seg in segments
        }
        for seg in segments:
            if not seg.get("contour") or seg.get("expect") not in JUDGED_EXPECTATIONS:
                continue
            key = "baseline" if seg["condition"] == "baseline" else seg["profile_id"]
            stats = profiles.setdefault(key, _stats())
            stats["judged"] += 1
            if seg.get("verdict") != "violation":
                continue
            stats["violations"] += 1
            if len(stats["violation_samples"]) < 5:
                stats["violation_samples"].append(
                    f"{seg['key']} \"{seg['text'][:22]}…\" {seg['expect']}→{seg['contour']}"
                )
            base = by_line.get(f"{seg['run']}:{seg['line_index']}:baseline")
            if seg["condition"] == "routed" and base and base.get("verdict") != "violation":
                stats["paired_defects"] += 1
    summary = {}
    for key, stats in profiles.items():
        cosines = stats["cosines"]
        mean = sum(cosines) / max(1, len(cosines))
        summary[key] = {
            "segments": len(cosines),
            "speaker_mean": to_fixed_number(mean, 4),
            "speaker_min": to_fixed_number(min(cosines), 4) if cosines else None,
            "prosody_judged": stats["judged"],
            "prosody_violations": stats["violations"],
            "paired_defects": stats["paired_defects"],
            "violation_samples": stats["violation_samples"],
        }
    return summary


def segment_meta(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        clip_id(entry): {"condition": entry.get("condition"), "profile_id": entry.get("profile_id")}
        for entry in (manifest.get("results") or [])
    }


def battery_markdown(battery_id: str, runs: Sequence[Any], summary: Mapping[str, Any]) -> str:
    rows = sorted(summary.items())
    samples = []
    for key, stats in summary.items():
        if stats["violation_samples"]:
            samples += [
                f"**{key} 위반:**",
                *[f"- {sample}" for sample in stats["violation_samples"]],
                "",
            ]
    return "\n".join(
        [
            f"# 배터리 {battery_id} ({len(runs)}개 런)",
            "",
            "| 그룹 | 세그 | 화자 mean | 화자 min | 억양 판정 n | 위반 | 짝위반 |",
            "|---|---|---|---|---|---|---|",
            *[
                f"| {key} | {stats['segments']} | {stats['speaker_mean']} | "
                f"{stats['speaker_min']} | {stats['prosody_judged']} | "
                f"{stats['prosody_violations']} | {stats['paired_defects']} |"
                for key, stats in rows
            ],
            "",
            *samples,
        ]
    )


async def run_battery(
    *,
    voice_id: Any,
    briefs: Sequence[str],
    deps: BatteryDeps,
    label: Any = None,
    speaker_profile: Any = None,
    speaker_profile_run: Any = None,
) -> dict[str, Any]:
    battery_id = f"battery-{label or format_run_id()}"
    work_dir = deps.work_root / "runs" / battery_id
    work_dir.mkdir(parents=True, exist_ok=True)

    # Validate the target before spending anything: the published snapshot must exist.
    voices = await load_voice_profile_snapshot(deps.ledger, voice_id)

    runs: list[dict[str, Any]] = []
    for index, brief in enumerate(briefs):
        deps.say(f"[battery] 런 {index + 1}/{len(briefs)}: {brief[:30]}…")
        outcome = await deps.run_batch(
            [
                f"--voice-id={voice_id}",
                "--generate-script",
                f"--script-brief={brief}",
                f"--temperature={BATCH_TEMPERATURE}",
                f"--top-p={BATCH_TOP_P}",
            ],
            deps=deps.ab,
        )
        run_id = outcome["run_id"]
        deps.say(f"[battery]   → {run_id} 채점 중")
        speaker = await deps.score_speaker_fn(
            run_id,
            deps=deps.scoring,
            profile=speaker_profile,
            profile_run=speaker_profile_run,
        )
        prosody = await deps.score_prosody_fn([run_id], deps=deps.scoring)
        manifest = load_manifest(deps.work_root / "results" / run_id)
        runs.append(
            {
                "run_id": run_id,
                "segment_meta": segment_meta(manifest),
                "speaker_scores": speaker["scores"],
                "prosody_segments": prosody["segments"],
            }
        )

    summary = aggregate(runs)
    registry = await deps.registry.load({})
    for profile in voices.profiles:
        stats = summary.get(profile["id"])
        if not stats:
            continue
        update_battery(
            registry,
            profile["id"],
            profile["reference_id"],
            {
                "speaker_mean": stats["speaker_mean"],
                "speaker_min": stats["speaker_min"],
                "judged": stats["prosody_judged"],
                "prosody_violations": stats["prosody_violations"],
                "paired_defects": stats["paired_defects"],
                "runs": [run["run_id"] for run in runs],
                "battery_id": battery_id,
            },
        )
    await deps.registry.save(registry, {})

    report = {
        "battery_id": battery_id,
        "voice_id": str(voice_id),
        "briefs": list(briefs),
        "runs": [run["run_id"] for run in runs],
        "summary": summary,
    }
    (work_dir / "battery-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    markdown = battery_markdown(battery_id, runs, summary)
    (work_dir / "battery-report.md").write_text(markdown, encoding="utf-8")
    deps.say(markdown)
    return report

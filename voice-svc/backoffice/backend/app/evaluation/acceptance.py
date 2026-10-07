"""``accept-model`` and ``stress-test`` — the two evidence commands over ``app.generation``.

Ports of ``voice-lab/tools/accept-emotion-model.mjs`` and
``voice-lab/tools/prosody-stress-test.mjs``. Both were argument parsing and console output
around ``collectAcceptanceEvidence``/``stressTestEmotion``, which already live in
:mod:`app.generation.evidence`; this module keeps that division.

Deliberate differences:

- The registry is the ledger (``--voice-id=<uuid>`` keys it), not a JSON document on disk.
- Cache directories live under the work root (``<work root>/runs/acceptance-<set>/…`` and
  ``<work root>/runs/stress-<set>-<axis>-v<n>``), which is what ``acceptance_plan(root=…)``
  already takes; the JS wrote inside the repository.
- The reference_id cross-check table compares the registry model with the **ledger's published**
  reference id (when ``--voice-id`` is given) instead of the product API's ``GET /voices`` set.
- ``accept-model`` produces a report and never a verdict: a human decides in blind listening.
  ``stress-test`` stays a gate and still returns exit code 2 when an axis fails.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice._js import UNDEFINED, prop, to_fixed
from app.domain.voice.acceptance_collect import (
    acceptance_plan,
    record_acceptance_on_registry,
)
from app.domain.voice.emotion_map import EMOTIONS
from app.domain.voice.registry import active_models, set_name_for
from app.generation.context import RunContext
from app.generation.evidence import (
    ACCEPTANCE_EMOTIONAL_SCRIPT,
    ACCEPTANCE_SCRIPT,
    collect_acceptance_evidence,
    evidence_script_path,
    evidence_work_root,
    stress_test_emotion,
)
from app.resources import VOICE_RESOURCES

ANCHOR_EMOTION = "neutral"
NEUTRAL_IS_THE_ANCHOR = "neutral은 비교 원점이다 — 증거 수집 대상이 아니다"


@dataclass
class EvidenceDeps:
    """Config, work root and the pipeline ports the two commands share."""

    config: Mapping[str, Any] = field(default_factory=dict)
    pipeline: Any = None  # app.generation.ports.PipelineDeps
    registry: Any = None
    ledger: Any = None
    work: Any = None  # app.generation.run_state.WorkRoot
    resources_root: Path = VOICE_RESOURCES
    out: TextIO | None = None
    language: str = "ko"

    def say(self, message: Any) -> None:
        if self.out is not None:
            print(message, file=self.out, flush=True)


def _context(deps: EvidenceDeps, run_id: str) -> RunContext:
    return RunContext(
        config=dict(deps.config),
        state={"run_id": run_id, "stage": "evidence", "language": deps.language},
        work=deps.work,
        deps=deps.pipeline,
        resources_root=deps.resources_root,
        out=deps.out or _Null(),
    )


class _Null:
    """A sink for stage logging when the caller wants silence."""

    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        return None


def latest_active(registry: Mapping[str, Any], emotion_id: str, version: Any = None) -> dict:
    candidates = active_models(registry, emotion_id)
    if not candidates:
        raise ValueError(f"{emotion_id}의 활성 모델이 원장에 없습니다")
    if version not in (None, "", False, UNDEFINED):
        model = next(
            (entry for entry in candidates if entry.get("version") == int(version)), None
        )
        if model is None:
            raise ValueError(f"{emotion_id} v{version} 를 찾지 못했습니다")
        return model
    return sorted(candidates, key=lambda entry: entry.get("version") or 0, reverse=True)[0]


def select_emotion_ids(raw: Any, *, include_neutral: bool) -> list[str]:
    if raw in (None, "", True, False, "all"):
        ids = [emotion["id"] for emotion in EMOTIONS]
        return ids if include_neutral else [i for i in ids if i != ANCHOR_EMOTION]
    return [value.strip() for value in str(raw).split(",") if value.strip()]


def count_misses(clips: Sequence[Mapping[str, Any]]) -> int:
    """Clips whose cached mp3 is not on disk — the Fish calls a real run would make."""

    return sum(1 for clip in clips if not Path(str(clip["mp3"])).is_file())


async def acceptance_targets(deps: EvidenceDeps, *, emotion_ids: Sequence[str], version: Any):
    registry = await deps.registry.load(deps.config)
    anchor = latest_active(registry, ANCHOR_EMOTION)
    context = _context(deps, "acceptance-plan")
    lines = json.loads(
        evidence_script_path(context, ACCEPTANCE_SCRIPT).read_text(encoding="utf-8")
    )["lines"]
    emotional = json.loads(
        evidence_script_path(context, ACCEPTANCE_EMOTIONAL_SCRIPT).read_text(encoding="utf-8")
    )["lines"]
    targets = []
    for emotion_id in emotion_ids:
        if emotion_id == ANCHOR_EMOTION:
            raise ValueError(NEUTRAL_IS_THE_ANCHOR)
        emotion = next((entry for entry in EMOTIONS if entry["id"] == emotion_id), None)
        if emotion is None:
            raise ValueError(f"알 수 없는 감정: {emotion_id}")
        model = latest_active(registry, emotion_id, version)
        plan = acceptance_plan(
            deps.config,
            emotion=emotion,
            model=model,
            anchor=anchor,
            lines=lines,
            emotional_lines=emotional.get(emotion_id) or [],
            root=str(evidence_work_root(context)),
        )
        targets.append(
            {
                "emotion": emotion,
                "model": model,
                "plan": plan,
                "target_misses": count_misses(
                    [*plan["targetClips"], *plan["emotionalTargetClips"]]
                ),
                "anchor_misses": count_misses(
                    [*plan["anchorClips"], *plan["emotionalAnchorClips"]]
                ),
            }
        )
    return registry, anchor, lines, targets


def acceptance_dry_run(
    deps: EvidenceDeps, *, anchor: Mapping[str, Any], lines: Sequence[Any], targets: Sequence
) -> dict[str, Any]:
    planned = sum(item["target_misses"] + item["anchor_misses"] for item in targets)
    script = evidence_script_path(_context(deps, "acceptance-plan"), ACCEPTANCE_EMOTIONAL_SCRIPT)
    script_note = f"축별 대본 ({script.relative_to(deps.resources_root).as_posix()})"
    return {
        "tool": "accept-emotion-model",
        "decision": "",
        "set": set_name_for(deps.config),
        "verdict_by": "human",
        "anchor": {
            "emotion": ANCHOR_EMOTION,
            "version": prop(anchor, "version"),
            "reference_id": prop(anchor, "reference_id"),
        },
        "our_voices_used_as_standard": False,
        "lines": {"neutral": len(lines), "emotional_per_axis": script_note},
        "targets": [
            {
                "emotion": item["emotion"]["id"],
                "version": prop(item["model"], "version"),
                "cues": item["plan"]["cues"],
                "target": {
                    "cached": len(item["plan"]["targetClips"])
                    + len(item["plan"]["emotionalTargetClips"])
                    - item["target_misses"],
                    "to_generate": item["target_misses"],
                },
                "anchor": {
                    "cached": len(item["plan"]["targetClips"])
                    + len(item["plan"]["emotionalTargetClips"])
                    - item["anchor_misses"],
                    "to_generate": item["anchor_misses"],
                },
            }
            for item in targets
        ],
        "planned_fish_calls": planned,
        "planned_llm_calls": 0,
        "writes": [item["plan"]["dir"] for item in targets],
    }


def _cell_line(feature: str, cell: Mapping[str, Any]) -> str:
    if not cell.get("n"):
        return f"    {feature:<20} 측정 없음"
    above = cell.get("above_noise")
    noise = "바닥 없음" if above is None else ("잡음 위" if above else "잡음 아래")
    envelope = cell.get("envelope")
    band = f"대역 {envelope['placement']}" if envelope else "기준 없음"
    median = cell.get("median")
    shown = to_fixed(median, 2) if isinstance(median, int | float) else "—"
    rate = round((cell.get("sign_rate") or 0) * 100)
    return f"    {feature:<20} Δ중앙값 {shown:>8} · 기대방향 {rate}% · {noise} · {band}"


async def accept_model(
    *,
    deps: EvidenceDeps,
    emotion: Any = None,
    version: Any = None,
    dry_run: bool = False,
    update_registry: bool = False,
    voice_id: Any = None,
) -> dict[str, Any]:
    emotion_ids = select_emotion_ids(emotion, include_neutral=False)
    registry, anchor, lines, targets = await acceptance_targets(
        deps, emotion_ids=emotion_ids, version=version
    )
    if dry_run:
        plan = acceptance_dry_run(deps, anchor=anchor, lines=lines, targets=targets)
        deps.say(json.dumps(plan, ensure_ascii=False, indent=2))
        return plan

    planned = sum(item["target_misses"] + item["anchor_misses"] for item in targets)
    deps.say(
        f"══ 인수 증거 수집 · {set_name_for(deps.config)} · 문장 {len(lines)}개 · "
        f"Fish {planned}회 예정 ══"
    )
    deps.say(f"  비교 원점: 중립 성우 v{prop(anchor, 'version')} + 각 축의 자기 태그")

    reports = []
    for item in targets:
        emotion_entry, model = item["emotion"], item["model"]
        context = _context(deps, f"acceptance-{emotion_entry['id']}")
        report = await collect_acceptance_evidence(
            context, emotion=emotion_entry, model=model, anchor=anchor
        )
        reports.append(report)
        evidence = report["evidence"]
        deps.say(
            f"\n[{emotion_entry['id']} v{prop(model, 'version')}] "
            f"태그 [{']['.join(report['cues'])}] · 짝 {evidence['pairs']} · "
            f"억양 위반 {report['prosody_violations']} → 합불은 청취에서"
        )
        for feature, cell in evidence["per_feature"].items():
            deps.say(_cell_line(feature, cell))
        for flag in evidence["flags"]:
            deps.say(f"    ⚠ {flag}")
        if update_registry:
            record_acceptance_on_registry(registry, emotion_entry["id"], report)
    if update_registry:
        await deps.registry.save(registry, deps.config)

    await _reference_id_table(deps, targets=targets, voice_id=voice_id)
    deps.say("\n증거 수집 완료 — 합불은 blind 청취 화면에서 사람이 낸다.")
    return {"reports": reports, "planned_fish_calls": planned}


async def _reference_id_table(
    deps: EvidenceDeps, *, targets: Sequence[Mapping[str, Any]], voice_id: Any
) -> None:
    """Registry model vs. the published ledger snapshot. Read-only, as in the JS."""

    deps.say("\n── reference_id 대조 (원장 후보 ↔ 발행본) ──")
    published: dict[str, Any] = {}
    if voice_id is not None and deps.ledger is not None:
        from app.evaluation.voice_snapshot import (  # noqa: PLC0415 - avoid an import cycle
            load_voice_profile_snapshot,
        )

        try:
            snapshot = await load_voice_profile_snapshot(deps.ledger, voice_id)
            published = {p["id"]: p["reference_id"] for p in snapshot.profiles}
        except Exception as error:  # noqa: BLE001 - the table prints "—", the command goes on
            deps.say(f"  (발행본을 읽지 못했습니다: {error})")
    for item in targets:
        emotion_id = item["emotion"]["id"]
        model_reference = str(item["model"]["reference_id"])
        remote = published.get(emotion_id)
        aligned = remote is not None and remote == model_reference
        shown = f"{remote[:8]}…" if isinstance(remote, str) else "—"
        deps.say(
            f"  {emotion_id:<13} 검사 {model_reference[:8]}… · 발행본 {shown}  "
            + ("일치" if aligned else "⚠ 불일치 — 이관은 사람이 한다")
        )


async def stress_test(
    *, deps: EvidenceDeps, emotion: Any = None, version: Any = None, reps: int = 10
) -> list[dict[str, Any]]:
    emotion_ids = select_emotion_ids(emotion, include_neutral=True)
    registry = await deps.registry.load(deps.config)
    results = []
    for emotion_id in emotion_ids:
        entry = next((item for item in EMOTIONS if item["id"] == emotion_id), None)
        if entry is None:
            raise ValueError(f"알 수 없는 감정: {emotion_id}")
        model = latest_active(registry, emotion_id, version)
        context = _context(deps, f"stress-{emotion_id}")
        results.append(
            await stress_test_emotion(
                context, registry=registry, emotion=entry, model=model, reps=int(reps)
            )
        )
        await deps.registry.save(registry, deps.config)

    deps.say("\n=== 요약 ===")
    for result in results:
        rate = to_fixed((result["success_rate"] or 0) * 100, 1)
        verdict = "PASS" if result["passed"] else "FAIL"
        deps.say(
            f"{result['emotion']} v{result['version']}: {rate}% "
            f"(위반 {result['violations']}/{result['measured']}) {verdict}"
        )
    return results

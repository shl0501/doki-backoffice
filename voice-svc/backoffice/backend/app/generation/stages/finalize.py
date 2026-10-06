"""Stage 4 — acceptance evidence, intonation stress, and the run's artifacts.

Source: voice-lab/generation/stages/40-finalize.mjs. Writes ``emotion-voices.<set>.json`` (under
``resources/voice/artifacts/``, where the JS wrote ``generation/artifacts/``) plus ``report.json``
and ``similarity-report.md`` in the run directory.
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.domain.voice._js import coalesce, js_str, prop, to_fixed, to_fixed_number, truthy
from app.domain.voice.acceptance_collect import record_acceptance_on_registry
from app.domain.voice.emotion_map import EMOTION_IDS, EMOTIONS
from app.domain.voice.stage_helpers import validate_emotion_voices
from app.generation.context import RunContext
from app.generation.evidence import collect_acceptance_evidence, stress_test_emotion
from app.generation.stages.design_base import StageError

DEFAULT_OUTPUT_FILE = "generation/artifacts/emotion-voices.1ai.json"


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def _write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _version_of(registry: Mapping[str, Any], state: Mapping[str, Any]) -> Any:
    def lookup(emotion_id: str, reference_id: Any) -> Any:
        for entry in coalesce(prop(registry["emotions"], emotion_id), []):
            if prop(entry, "reference_id") == reference_id:
                return prop(entry, "version")
        return prop(state["emotions"][emotion_id], "pending_version")

    return lookup


async def _collect_evidence(ctx: RunContext) -> None:
    """Acceptance evidence and the stress test, both charged to the run budget."""

    config, state = ctx.config, ctx.state
    loop = config["emotion_loop"]
    acceptance_enabled = prop(loop, "acceptance_evidence") is not False
    stress_reps = coalesce(prop(loop, "auto_stress_reps"), 0)
    if not acceptance_enabled and stress_reps <= 0:
        return

    registry = await ctx.deps.registry.load(config)
    version_of = _version_of(registry, state)
    anchor = {
        "reference_id": state["emotions"]["neutral"]["reference_id"],
        "version": version_of("neutral", state["emotions"]["neutral"]["reference_id"]),
    }

    def on_tts() -> None:
        ctx.consume("tts_calls")

    for emotion in EMOTIONS:
        record = state["emotions"][emotion["id"]]
        model = {
            "reference_id": record["reference_id"],
            "version": version_of(emotion["id"], record["reference_id"]),
        }

        if (
            acceptance_enabled
            and emotion["id"] != "neutral"
            and not truthy(prop(record, "acceptance_evidence"))
        ):
            report = await collect_acceptance_evidence(
                ctx, emotion=emotion, model=model, anchor=anchor, on_tts=on_tts
            )
            record["acceptance_evidence"] = {
                "flags": report["evidence"]["flags"],
                "verdict_by": "human",
            }
            record_acceptance_on_registry(registry, emotion["id"], report, clock=ctx.clock)
            ctx.log(
                f"{emotion['id']} 인수 증거: 플래그 {len(report['evidence']['flags'])}개 "
                "— 합불은 청취에서"
            )
            ctx.save()

        if stress_reps > 0 and not truthy(prop(record, "stress")):
            result = await stress_test_emotion(
                ctx,
                registry=registry,
                emotion=emotion,
                model=model,
                reps=stress_reps,
                on_tts=on_tts,
            )
            record["stress"] = {
                "success_rate": result["success_rate"],
                "violations": result["violations"],
                "passed": result["passed"],
            }
            ctx.save()
    await ctx.deps.registry.save(registry, config)


async def run(ctx: RunContext) -> dict[str, Any]:
    config, state = ctx.config, ctx.state

    missing = [
        emotion_id
        for emotion_id in EMOTION_IDS
        if not truthy(prop(state["emotions"].get(emotion_id), "reference_id"))
        or not truthy(prop(prop(state["emotions"].get(emotion_id), "final_gate"), "passed"))
    ]
    if missing:
        raise StageError(f"미완성 감정이 있습니다: {', '.join(missing)}")

    await _collect_evidence(ctx)

    # base + every emotion axis: the centroid similarity matrix.
    base_centroid = json.loads(
        Path(ctx.abs(state["design"]["centroid_path"])).read_text(encoding="utf-8")
    )["centroid"]
    entries = [
        {"key": "base", "centroid": base_centroid},
        *(
            {"key": emotion["id"], "centroid": state["emotions"][emotion["id"]]["centroid"]}
            for emotion in EMOTIONS
        ),
    ]
    matrix: dict[str, dict[str, float]] = {}
    for row in entries:
        matrix[row["key"]] = {
            col["key"]: to_fixed_number(cosine(row["centroid"], col["centroid"]), 4)
            for col in entries
        }

    output = validate_emotion_voices(
        {
            "version": 1,
            "created_at": ctx.clock(),
            "run_id": state["run_id"],
            "tts_model": config["fish"]["model"],
            "threshold": {
                "t_op": state["design"]["t_op_final"],
                "calibration_threshold_eer": state["calibration"]["threshold_eer"],
                "calibration_eer": state["calibration"]["eer"],
                "calibration_auc": state["calibration"]["auc"],
                "reanchor": state["design"]["reanchor"],
            },
            "base": {
                "reference_id": state["design"]["base_reference_id"],
                "centroid_within": state["design"]["ko_within"],
            },
            "profiles": [
                {
                    "emotion": emotion["id"],
                    "label_ko": emotion["label_ko"],
                    "reference_id": state["emotions"][emotion["id"]]["reference_id"],
                    "primary_cues": emotion["cue_ladder"][0],
                    "gate": {
                        "mean": state["emotions"][emotion["id"]]["final_gate"]["mean"],
                        "min": state["emotions"][emotion["id"]]["final_gate"]["min"],
                    },
                    "clone_clip_count": len(state["emotions"][emotion["id"]]["clone_clips"]),
                }
                for emotion in EMOTIONS
            ],
            "similarity_matrix": matrix,
        }
    )

    # The set artifact goes into the run folder (mirrored to S3 with the rest of the run), not into
    # resources/ — that is the source tree / image, and nothing reads the file back from there.
    output_name = Path(str(coalesce(prop(config, "output_file"), DEFAULT_OUTPUT_FILE))).name
    output_path = Path(ctx.run_dir) / output_name
    _write_json(output_path, output)

    report = {
        "run_id": state["run_id"],
        "budget_used": state["budget"],
        "budget_caps": config["budget"],
        "calibration": state["calibration"],
        "design": {k: v for k, v in state["design"].items() if k != "candidates"},
        "emotions": {},
        "similarity_matrix": matrix,
    }
    for emotion_id in EMOTION_IDS:
        record = state["emotions"][emotion_id]
        attempts = len(record["attempts"])
        pass_rate = len(record["passed_clips"]) / attempts if attempts else 0
        report["emotions"][emotion_id] = {
            "reference_id": record["reference_id"],
            "attempts": attempts,
            "passed": len(record["passed_clips"]),
            "pass_rate": to_fixed_number(pass_rate, 3),
            "tts_used": record["tts_used"],
            "final_gate": record["final_gate"],
            "acceptance": coalesce(prop(record, "acceptance_evidence"), None),
            "stress": coalesce(prop(record, "stress"), None),
        }
    _write_json(Path(ctx.run_dir) / "report.json", report)

    markdown = _similarity_report(ctx, report, entries, matrix)
    (Path(ctx.run_dir) / "similarity-report.md").write_text(markdown, encoding="utf-8")

    state["stage"] = "done"
    state["status"] = "done"
    ctx.log(
        f"완료. 산출물: {output_path}, 리포트: {Path(ctx.run_dir) / 'similarity-report.md'}"
    )
    return ctx.save()


def _similarity_report(
    ctx: RunContext,
    report: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    matrix: Mapping[str, Mapping[str, float]],
) -> str:
    config, state = ctx.config, ctx.state
    calibration, design = state["calibration"], state["design"]
    lines = [
        f"# voice-lab 결과 ({state['run_id']})",
        "",
        f"- 보정: EER={to_fixed(calibration['eer'], 4)}, AUC={to_fixed(calibration['auc'], 4)}, "
        f"threshold_eer={to_fixed(calibration['threshold_eer'], 4)}",
        f"- 운용 임계값 T_op={to_fixed(design['t_op_final'], 4)} ({design['reanchor']['reason']})",
        f"- base reference_id: `{design['base_reference_id']}`",
        "",
        "## 감정 프로필",
        "",
        "| 감정 | reference_id | 게이트 mean | 게이트 min | 시도 | 통과율 |",
        "|---|---|---|---|---|---|",
    ]
    for emotion in EMOTIONS:
        record = state["emotions"][emotion["id"]]
        summary = report["emotions"][emotion["id"]]
        lines.append(
            f"| {emotion['label_ko']}({emotion['id']}) | `{record['reference_id']}` | "
            f"{to_fixed(record['final_gate']['mean'], 4)} | "
            f"{to_fixed(record['final_gate']['min'], 4)} | {summary['attempts']} | "
            f"{to_fixed(summary['pass_rate'] * 100, 0)}% |"
        )
    lines += [
        "",
        f"## centroid 유사도 행렬 (base + {len(EMOTIONS)}감정)",
        "",
        f"| | {' | '.join(entry['key'] for entry in entries)} |",
        f"|---|{'|'.join('---' for _ in entries)}|",
    ]
    for row in entries:
        cells = " | ".join(to_fixed(matrix[row["key"]][col["key"]], 4) for col in entries)
        lines.append(f"| **{row['key']}** | {cells} |")
    lines += [
        "",
        "## 검증 상태 — 감정 합불은 사람 청취 대기",
        "",
        "화자·억양은 기계가 걸렀지만 **감정이 실렸는지의 합불은 이 리포트에 없다** "
        "— blind 청취가 낸다.",
        "",
    ]
    for emotion in EMOTIONS:
        record = state["emotions"][emotion["id"]]
        flags = coalesce(prop(prop(record, "acceptance_evidence"), "flags"), [])
        stress = prop(record, "stress")
        parts = [
            "인수: 비교 원점"
            if emotion["id"] == "neutral"
            else (
                f"인수 증거 플래그 {len(flags)}개"
                if truthy(prop(record, "acceptance_evidence"))
                else "인수 증거 없음"
            ),
            f"스트레스 {to_fixed(stress['success_rate'] * 100, 1)}% "
            f"({'PASS' if stress['passed'] else 'FAIL'})"
            if truthy(stress)
            else "스트레스 미실행",
        ]
        suffix = f" — {' / '.join(js_str(flag) for flag in flags)}" if flags else ""
        lines.append(f"- {emotion['label_ko']}({emotion['id']}): {' · '.join(parts)}{suffix}")
    lines += [
        "",
        "## 예산 사용",
        "",
        f"- TTS: {js_str(state['budget']['tts_calls'])}/{js_str(config['budget']['tts_calls'])}",
        f"- voice-design: {js_str(state['budget']['voice_design_requests'])}/"
        f"{js_str(config['budget']['voice_design_requests'])}",
        f"- 모델 생성: {js_str(state['budget']['model_creates'])}/"
        f"{js_str(config['budget']['model_creates'])}",
        "",
    ]
    return "\n".join(lines)

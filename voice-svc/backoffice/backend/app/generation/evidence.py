"""Acceptance evidence and the intonation stress test — generation, measurement and caching.

Sources: voice-lab/lib/acceptance-collect.mjs (``collectAcceptanceEvidence``) and
voice-lab/lib/prosody-stress.mjs (``stressTestEmotion``). The pure assembly is already ported
(:mod:`app.domain.voice.acceptance`, :mod:`app.domain.voice.acceptance_collect`); what is left
here is the I/O the pipeline's finalize stage and the Task 6 operational commands share.

Both take ``on_tts``: the pipeline charges its run budget on every Fish call, a stand-alone CLI
run passes nothing. Caches live under ``<work root>/runs/acceptance-<set>/`` and
``<work root>/runs/stress-<set>-<axis>-v<version>/``, so re-checking an unchanged model is free.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from app.domain.voice._js import coalesce, js_str, prop, to_fixed, to_fixed_number, truthy
from app.domain.voice.acceptance import build_acceptance_evidence
from app.domain.voice.acceptance_collect import acceptance_plan
from app.domain.voice.emotion_map import annotate
from app.domain.voice.pipeline_config import build_tts_request
from app.domain.voice.prosody_rules import expectation_for_text, judge_contour
from app.domain.voice.registry import set_name_for
from app.generation.context import RunContext
from app.generation.workspace import ensure_directory

ACCEPTANCE_SCRIPT = "assets/acceptance-script-ko.json"
ACCEPTANCE_EMOTIONAL_SCRIPT = "assets/acceptance-emotional-script-ko.json"
STRESS_SCRIPT = "assets/prosody-stress-script-ko.json"
REFERENCE_DOC = "data/emotion-reference/emotion-reference.ravdess.json"

STRESS_PASS_RATE = 0.99
STRESS_MEASURED_SHARE = 0.9
PROGRESS_EVERY = 20

EMOTIONAL_NOTE = (
    "감정 대본 조건: 같은 글을 양쪽이 읽어 글 효과는 상쇄. "
    "RAVDESS 대역과는 조건이 달라 참고만"
)
NO_EMOTIONAL_NOTE = (
    "감정 대본 없음 — assets/acceptance-emotional-script-ko.json에 이 축 항목이 없다"
)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _evidence_language(ctx: RunContext) -> str:
    return (
        ctx.config["emotion_loop"]
        .get("evidence_language_by_voice_language", {})
        .get(ctx.state.get("language"), "ko")
    )


def evidence_script_path(ctx: RunContext, default: str) -> Path:
    """Voice 언어별 인수·억양 대본을 고르며 매핑이 없으면 기존 한국어 대본을 쓴다."""

    language = _evidence_language(ctx)
    return ctx.resource(f"{default.removesuffix('-ko.json')}-{language}.json")


def evidence_work_root(ctx: RunContext) -> Path:
    """실제 대본 언어로 캐시를 나누며 한국어 fallback의 기존 경로를 유지한다."""

    language = _evidence_language(ctx)
    return ctx.work.root if language == "ko" else ctx.work.root / "evidence" / language


def _write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def _generate_missing(
    ctx: RunContext,
    *,
    clips: Sequence[Mapping[str, Any]],
    reference_id: Any,
    cues: Sequence[str],
    on_tts: Callable[[], Any] | None,
) -> int:
    generated = 0
    for clip in clips:
        if Path(clip["mp3"]).exists():
            continue
        if on_tts is not None:
            on_tts()
        await ctx.deps.fish.request_audio(
            endpoint=ctx.config["fish"]["tts_endpoint"],
            model=ctx.config["fish"]["model"],
            request=build_tts_request(
                ctx.config, text=annotate(clip["text"], cues), reference_id=reference_id
            ),
            output_path=clip["mp3"],
        )
        generated += 1
    return generated


async def _measure_clips(
    ctx: RunContext, clips: Sequence[Mapping[str, Any]], directory: str
) -> dict[Any, dict[str, Any]]:
    wavs = []
    for clip in clips:
        wav = Path(directory) / "wav" / f"{clip['id']}.wav"
        if not wav.exists():
            await ctx.deps.ffmpeg.to_wav_16k_mono(clip["mp3"], str(wav))
        wavs.append({"id": clip["id"], "wav": str(wav)})
    return await ctx.deps.prosody.measure_contours(wavs)


def _count_prosody_violations(
    lines: Sequence[Any], contours: Mapping[Any, Mapping[str, Any]], id_of: Callable[[int], Any]
) -> int:
    violations = 0
    for index, text in enumerate(lines):
        contour = contours.get(id_of(index))
        if not truthy(prop(contour, "ok")):
            continue
        if (
            judge_contour(
                expectation_for_text(text),
                contour.get("contour"),
                contour.get("final_delta_st"),
            )
            == "violation"
        ):
            violations += 1
    return violations


async def collect_acceptance_evidence(
    ctx: RunContext,
    *,
    emotion: Mapping[str, Any],
    model: Mapping[str, Any],
    anchor: Mapping[str, Any],
    on_tts: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """One axis' acceptance report: the axis voice vs. this run's neutral voice, same tags.

    Up to 36 Fish calls per axis (12 neutral-script + 6 emotional lines, both voices); the
    neutral takes are cached by a hash of voice, cues, text and TTS settings.
    """

    config = ctx.config
    lines = _load_json(evidence_script_path(ctx, ACCEPTANCE_SCRIPT))["lines"]
    emotional_lines = coalesce(
        prop(
            _load_json(evidence_script_path(ctx, ACCEPTANCE_EMOTIONAL_SCRIPT))["lines"],
            emotion["id"],
        ),
        [],
    )
    reference = _load_json(ctx.resource(REFERENCE_DOC))
    plan = acceptance_plan(
        config,
        emotion=emotion,
        model=model,
        anchor=anchor,
        lines=lines,
        emotional_lines=emotional_lines,
        root=str(evidence_work_root(ctx)),
    )

    ensure_directory(Path(plan["dir"]) / "mp3")
    ensure_directory(Path(plan["anchorDir"]) / "mp3")
    made_target = await _generate_missing(
        ctx,
        clips=[*plan["targetClips"], *plan["emotionalTargetClips"]],
        reference_id=model["reference_id"],
        cues=plan["cues"],
        on_tts=on_tts,
    )
    made_anchor = await _generate_missing(
        ctx,
        clips=[*plan["anchorClips"], *plan["emotionalAnchorClips"]],
        reference_id=anchor["reference_id"],
        cues=plan["cues"],
        on_tts=on_tts,
    )

    target_contours = await _measure_clips(ctx, plan["targetClips"], plan["dir"])
    anchor_contours = await _measure_clips(ctx, plan["anchorClips"], plan["anchorDir"])
    paired_rows = [
        {
            "text_id": clip["id"],
            "target": target_contours.get(clip["id"]),
            "anchor": anchor_contours.get(plan["anchorClips"][index]["id"]),
        }
        for index, clip in enumerate(plan["targetClips"])
    ]
    evidence = build_acceptance_evidence(
        axis=emotion["id"], paired_rows=paired_rows, reference=reference
    )
    prosody_violations = _count_prosody_violations(
        lines, target_contours, lambda index: plan["targetClips"][index]["id"]
    )

    emotional_evidence = None
    emotional_prosody_violations = None
    if emotional_lines:
        emotional_target = await _measure_clips(ctx, plan["emotionalTargetClips"], plan["dir"])
        emotional_anchor = await _measure_clips(
            ctx, plan["emotionalAnchorClips"], plan["anchorDir"]
        )
        emotional_rows = [
            {
                "text_id": clip["id"],
                "target": emotional_target.get(clip["id"]),
                "anchor": emotional_anchor.get(plan["emotionalAnchorClips"][index]["id"]),
            }
            for index, clip in enumerate(plan["emotionalTargetClips"])
        ]
        emotional_evidence = build_acceptance_evidence(
            axis=emotion["id"], paired_rows=emotional_rows, reference=reference
        )
        emotional_prosody_violations = _count_prosody_violations(
            emotional_lines,
            emotional_target,
            lambda index: plan["emotionalTargetClips"][index]["id"],
        )

    report = {
        "tool": "accept-emotion-model",
        "decision": "",
        "set": set_name_for(config),
        "emotion": emotion["id"],
        "version": prop(model, "version"),
        "reference_id": model["reference_id"],
        "cues": plan["cues"],
        "anchor": {
            "emotion": "neutral",
            "version": coalesce(prop(anchor, "version"), None),
            "reference_id": anchor["reference_id"],
        },
        "generated_new": {"target": made_target, "anchor": made_anchor},
        "prosody_violations": prosody_violations,
        "our_voices_used_as_standard": False,
        "reference_corpus": coalesce(prop(prop(reference, "corpus"), "id"), None),
        "evidence": evidence,
        "evidence_emotional": emotional_evidence,
        "prosody_violations_emotional": emotional_prosody_violations,
        "emotional_note": EMOTIONAL_NOTE if emotional_lines else NO_EMOTIONAL_NOTE,
        "generated_at": ctx.clock(),
    }
    _write_json(Path(plan["dir"]) / "acceptance-report.json", report)
    return report


async def stress_test_emotion(
    ctx: RunContext,
    *,
    registry: dict[str, Any],
    emotion: Mapping[str, Any],
    model: Mapping[str, Any],
    reps: int,
    on_tts: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Sentence-final intonation of a finished model: 12 lines x ``reps``, 99% must pass."""

    config = ctx.config
    script = _load_json(evidence_script_path(ctx, STRESS_SCRIPT))
    lines = prop(script["lines"], emotion["id"])
    if not truthy(lines) or not len(lines):
        raise ValueError(f"스트레스 대본에 {emotion['id']} 줄이 없습니다.")
    primary_cues = emotion["cue_ladder"][0]

    work_dir = Path(
        ensure_directory(
            evidence_work_root(ctx)
            / "runs"
            / f"stress-{set_name_for(config)}-{emotion['id']}-v{js_str(prop(model, 'version'))}"
        )
    )

    clips = []
    generated = 0
    for line_index, text in enumerate(lines):
        for rep in range(reps):
            clip_id = f"l{line_index:02d}-r{rep:02d}"
            mp3 = work_dir / "mp3" / f"{clip_id}.mp3"
            clips.append({"id": clip_id, "mp3": str(mp3), "text": text})
            if mp3.exists():
                continue
            ensure_directory(work_dir / "mp3")
            if on_tts is not None:
                on_tts()
            await ctx.deps.fish.request_audio(
                endpoint=config["fish"]["tts_endpoint"],
                model=config["fish"]["model"],
                request=build_tts_request(
                    config,
                    text=annotate(text, primary_cues),
                    reference_id=model["reference_id"],
                ),
                output_path=str(mp3),
            )
            generated += 1
            if generated % PROGRESS_EVERY == 0:
                ctx.say(f"  [{emotion['id']}] 생성 {generated}...")

    contours = await _measure_clips(ctx, clips, str(work_dir))

    measured = 0
    violations = 0
    soft = 0
    violation_list = []
    for clip in clips:
        contour = contours.get(clip["id"])
        if not truthy(prop(contour, "ok")):
            continue
        verdict = judge_contour(
            expectation_for_text(clip["text"]),
            contour.get("contour"),
            contour.get("final_delta_st"),
        )
        measured += 1
        if verdict == "violation":
            violations += 1
            violation_list.append(
                {
                    "id": clip["id"],
                    "text": clip["text"],
                    "delta_st": contour.get("final_delta_st"),
                }
            )
        elif verdict == "soft":
            soft += 1
    rate = 1 - violations / measured if measured > 0 else 0
    passed = measured >= len(clips) * STRESS_MEASURED_SHARE and rate >= STRESS_PASS_RATE

    result = {
        "emotion": emotion["id"],
        "version": prop(model, "version"),
        "reference_id": model["reference_id"],
        "total": len(clips),
        "generated_new": generated,
        "measured": measured,
        "violations": violations,
        "soft": soft,
        "success_rate": to_fixed_number(rate, 4),
        "passed": passed,
        "violation_list": violation_list,
        "work_dir": ctx.rel(work_dir),
    }
    _write_json(work_dir / "stress-report.json", result)
    ctx.say(
        f"[{emotion['id']} v{js_str(prop(model, 'version'))}] {measured}판정 / "
        f"위반 {violations} / soft {soft} → 성공률 {to_fixed(rate * 100, 1)}% "
        f"{'PASS' if passed else 'FAIL'}"
    )

    for entry in coalesce(prop(registry["emotions"], emotion["id"]), []):
        if prop(entry, "reference_id") == model["reference_id"]:
            entry["stress"] = {
                "n": len(clips),
                "measured": measured,
                "violations": violations,
                "soft": soft,
                "success_rate": result["success_rate"],
                "passed": passed,
                "updated_at": ctx.clock(),
            }
            break
    return result

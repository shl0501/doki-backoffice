"""Stage 1 — same/diff speaker-similarity distributions from popular voices, and T_op.

Source: voice-lab/generation/stages/10-calibration.mjs. Thresholds: docs/emotion/calibration.md.

``config.calibration.artifact`` short-circuits the whole stage: the pre-built artifact is
validated against the current config and loaded, costing zero TTS.

The popular-voice language (and the calibration script read by those voices) is chosen per
Voice language through ``config.calibration.language_by_voice_language`` — ko→ja, ja→ja,
en→en, hi→hi in the shipped sets. It is recorded in ``state.calibration.language`` so a resume keeps
the same catalogue even if the mapping changes later.
"""

import json
from pathlib import Path
from typing import Any

from app.domain.voice._js import UNDEFINED, js_str, prop, to_fixed, truthy
from app.domain.voice.emotion_map import EMOTION_IDS, annotate
from app.domain.voice.ffmpeg_args import safe_file_id
from app.domain.voice.pipeline_config import build_tts_request, resolved_calibration
from app.domain.voice.speaker_calibration import (
    build_calibration_pairs,
    calibration_state_from_artifact,
    validate_calibration_artifact,
)
from app.domain.voice.thresholds import operational_threshold
from app.generation.context import RunContext
from app.generation.pipeline_defaults import DEFAULT_SCRIPT_LANGUAGE
from app.generation.workspace import clean_work_directory, ensure_directory, work_directory


def calibration_script_path(language: str) -> str:
    """One committed script per calibration language (``assets/calibration-script-<lang>.json``)."""

    return f"assets/calibration-script-{language}.json"


def _artifact_path(ctx: RunContext, artifact: str) -> Path:
    """Absolute paths are honoured as the JS did; a relative one is a resources path."""

    candidate = Path(artifact)
    return candidate if candidate.is_absolute() else ctx.resource(artifact)


async def run(ctx: RunContext) -> dict[str, Any]:
    config, state = ctx.config, ctx.state
    # Old states (before 2026-09-25) carry no language: they were Korean runs.
    voice_language = (
        js_str(state["language"]) if truthy(prop(state, "language")) else DEFAULT_SCRIPT_LANGUAGE
    )
    cal = resolved_calibration(config, voice_language)
    cal_language = cal["language"]
    stage_dir = Path(ctx.run_dir) / "calibration"
    work_dir = work_directory(ctx.run_dir, "calibration")

    if prop(prop(state, "calibration"), "t_op") is not UNDEFINED:
        ctx.log("calibration 이미 완료 — 건너뜀")
        state["stage"] = "design-base"
        saved = ctx.save()
        clean_work_directory(work_dir)
        return saved

    artifact_setting = prop(cal, "artifact")
    if truthy(artifact_setting):
        path = _artifact_path(ctx, str(artifact_setting))
        artifact = validate_calibration_artifact(
            json.loads(path.read_text(encoding="utf-8")), {**config, "calibration": cal}
        )
        state["calibration"] = {
            **calibration_state_from_artifact(artifact, path=str(artifact_setting)),
            "language": cal_language,
        }
        state["stage"] = "design-base"
        generated = prop(artifact, "generated_at")
        ctx.log(
            f"보정 아티팩트 로드: {artifact_setting} — "
            f"T_op={to_fixed(state['calibration']['t_op'], 4)}, "
            f"{len(state['calibration']['voices'])}성우, "
            f"생성 {generated if truthy(generated) else '?'} (TTS 0회)"
        )
        return ctx.save()

    # 1) Popular voices. A list already in state is not searched again — and the language it
    #    was searched in stays with it, so the script below matches the voices on resume.
    if not truthy(prop(prop(state, "calibration"), "voices")):
        ctx.log(
            f"인기 보이스 검색: language={cal_language} (Voice 언어 {voice_language}), "
            f"sort_by={cal['sort_by']}, {cal['voice_count']}명"
        )
        voices = await ctx.deps.fish.search_trained_voices(
            language=cal_language, sort_by=cal["sort_by"], limit=cal["voice_count"]
        )
        state["calibration"] = {"voices": voices, "language": cal_language}
        ctx.save()
        ctx.log(
            "\n".join(
                f"  [{index}] {voice['title']} (tasks={voice['task_count']})"
                for index, voice in enumerate(voices)
            )
        )
    voices = state["calibration"]["voices"]
    if truthy(prop(state["calibration"], "language")):
        cal_language = js_str(state["calibration"]["language"])

    # 2) Calibration script in the voices' language: lines_per_emotion lines per axis.
    script = json.loads(
        ctx.resource(calibration_script_path(cal_language)).read_text(encoding="utf-8")
    )
    if prop(script, "language") is not UNDEFINED and script["language"] != cal_language:
        raise ValueError(
            f"보정 대본 {calibration_script_path(cal_language)} 의 language 가 "
            f"{script['language']} 입니다 (기대 {cal_language})."
        )
    lines: list[dict[str, Any]] = []
    for emotion_id in EMOTION_IDS:
        pool = [line for line in script["lines"] if line["emotion"] == emotion_id]
        if len(pool) < cal["lines_per_emotion"]:
            raise ValueError(
                f"보정 대본에 {emotion_id} 줄이 부족합니다 "
                f"({len(pool)} < {cal['lines_per_emotion']})"
            )
        lines.extend(pool[: cal["lines_per_emotion"]])

    # 3) voice x line TTS, skipping clips already on disk (per-clip idempotency).
    audio_dir = Path(ensure_directory(stage_dir / "audio"))
    clips: list[dict[str, Any]] = []
    for voice_index, voice in enumerate(voices):
        for line_index, line in enumerate(lines):
            clip_id = safe_file_id(f"v{voice_index}-{line['emotion']}-{line_index}")
            output_path = audio_dir / f"{clip_id}.mp3"
            clips.append(
                {
                    "id": clip_id,
                    "voiceIndex": voice_index,
                    "emotion": line["emotion"],
                    "source": str(output_path),
                }
            )
            if output_path.exists():
                continue
            ctx.consume("tts_calls")
            request = build_tts_request(
                config,
                text=annotate(line["text"], line.get("cues") or []),
                reference_id=voice["reference_id"],
            )
            ctx.log(f"TTS {len(clips)}/{len(voices) * len(lines)}: {clip_id}")
            await ctx.deps.fish.request_audio(
                endpoint=config["fish"]["tts_endpoint"],
                model=config["fish"]["model"],
                request=request,
                output_path=str(output_path),
            )
            ctx.save()

    # 4) Preprocess and embed.
    prepared_result = await ctx.deps.ffmpeg.prepare_for_embedding(
        clips,
        str(Path(work_dir) / "wav"),
        min_seconds=config["embedding"]["min_clip_seconds_embed"],
    )
    prepared, skipped = prepared_result["prepared"], prepared_result["skipped"]
    if skipped:
        ctx.log(
            f"짧아서 제외된 클립 {len(skipped)}개: "
            + ", ".join(str(entry["id"]) for entry in skipped)
        )
    embeddings = await ctx.deps.speaker.embed(prepared)
    prepared_ids = {clip["id"] for clip in prepared}

    # 5) same/diff pairs (fixed seed) — the same builder the calibration tool uses.
    pairs = build_calibration_pairs(
        clips=clips,
        prepared_ids=prepared_ids,
        seed=cal["seed"],
        diff_pair_count=cal["diff_pair_count"],
    )["pairs"]

    # 6) EER calibration and the operational threshold.
    calibration = ctx.deps.speaker.calibrate_threshold(embeddings, pairs)
    t_op = operational_threshold(calibration, margin=cal["margin"], sigma_mult=cal["sigma_mult"])

    state["calibration"] = {
        "voices": voices,
        "language": cal_language,
        "eer": calibration["eer"],
        "auc": calibration["auc"],
        "threshold_eer": calibration["threshold_eer"],
        "same": calibration["same"],
        "diff": calibration["diff"],
        "t_op": t_op,
        "skipped_clips": skipped,
    }
    state["stage"] = "design-base"
    ctx.log(
        f"보정 완료: EER={to_fixed(calibration['eer'], 4)}, "
        f"threshold_eer={to_fixed(calibration['threshold_eer'], 4)}, "
        f"AUC={to_fixed(calibration['auc'], 4)}, T_op={to_fixed(t_op, 4)}"
    )
    saved = ctx.save()
    clean_work_directory(work_dir)
    return saved

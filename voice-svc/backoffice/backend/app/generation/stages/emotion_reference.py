"""The literature emotion gate's per-speaker reference: the neutral pool and what is read off it.

Design: pipeline-design.md §3 "문헌 감정 게이트". Runs inside Stage 3, once the base the emotional
axes synthesize from is settled (after the neutral promotion), and again if that base changes.

Every line of ``assets/neutral-pool-<language>.json`` is synthesized with ``[calm]``, and that one
set of takes gives

    stats        median / MAD per feature                — what "this speaker, unmoved" measures
    thresholds   0.9 quantile of the pool's own scores   — how far a clip must sit toward an axis
    quality      transcript p95 and MOS p5               — the content / naturalness pass marks

Nothing is tuned by hand and nothing else is synthesized. (emotion-goldset drew the thresholds
from a separate control set — neutral sentences under other axes' cues. On its clips the pool
alone gives the same verdict for 97% of takes, so that set is not bought here.)
The result lives in ``state.emotion_gate``; the audio stays under ``emotion-gate/reference/``.
"""

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.domain.voice._js import js_str, truthy
from app.domain.voice.emotion_map import annotate, cues_for_attempt
from app.domain.voice.literature_gate import (
    GATE_KIND,
    GATED_AXES,
    MIN_POOL_CLIPS,
    NEUTRAL_PASS_RATE,
    pool_stats,
    pool_thresholds,
)
from app.domain.voice.pipeline_config import build_tts_request
from app.domain.voice.quality_gate import quality_thresholds
from app.generation.context import RunContext
from app.generation.workspace import clean_work_directory, ensure_directory, work_directory

POOL_LINES_ESTIMATE = 150  # the ko asset; the dry-run plan quotes this
SAVE_EVERY = 10
THRESHOLDS_FROM = "pool"


def reference_tts_estimate() -> int:
    return POOL_LINES_ESTIMATE


def neutral_pool_lines(ctx: RunContext, language: str) -> list[str] | None:
    path = ctx.resource(f"assets/neutral-pool-{language}.json")
    if not path.exists():
        return None
    lines = json.loads(path.read_text(encoding="utf-8")).get("lines") or []
    return [js_str(line).strip() for line in lines if js_str(line).strip()]


def quality_wants(settings: Mapping[str, Any]) -> list[str]:
    """The quality gates the config asks for, in the order they run (cheap one last)."""

    return [name for name in ("transcript", "mos") if settings.get(name)]


def reference_is_current(
    state: Mapping[str, Any], *, extractor: str, wants: list[str] | None = None
) -> bool:
    """A reference built another way (an older run drew its marks from a control set) is not
    current: it is rebuilt from the pool clips already on disk, without buying anything."""

    built = state.get("emotion_gate") or {}
    return (
        built.get("kind") == GATE_KIND
        and built.get("extractor") == extractor
        and built.get("thresholds_from") == THRESHOLDS_FROM
        and (built.get("quality_wants") or []) == (wants or [])
        and built.get("base_reference_id") == state["design"]["base_reference_id"]
        and (truthy(built.get("thresholds")) or truthy(built.get("disabled")))
    )


def _disable(ctx: RunContext, base: dict[str, Any], reason: str) -> dict[str, Any]:
    ctx.state["emotion_gate"] = {**base, "disabled": reason, "built_at": ctx.clock()}
    ctx.log(f"⚠ 문헌 감정 게이트를 이 런에서 끈다: {reason}")
    ctx.save()
    return ctx.state["emotion_gate"]


async def measure_pool_quality(
    ctx: RunContext, pool: list[dict[str, Any]], *, language: str, wants: list[str]
) -> dict[str, Any]:
    """Transcript and MOS pass marks from the pool clips (``{id, wav, text}``)."""

    if not wants or ctx.deps.quality is None:
        return {}
    clips = [{"id": item["id"], "wav": item["wav"], "text": item["text"]} for item in pool]
    transcripts: dict[Any, Any] = {}
    scores: dict[Any, Any] = {}
    if "transcript" in wants:
        ctx.log(f"  중립 풀 전사 {len(clips)}클립 (CPU — 몇 분 걸린다)")
        transcripts = await ctx.deps.quality.transcribe(clips, language=language)
    if "mos" in wants:
        ctx.log(f"  중립 풀 자연스러움(UTMOS) {len(clips)}클립")
        scores = await ctx.deps.quality.mos(clips)
    rows = [
        {
            "script": item["text"],
            "transcript": transcripts.get(item["id"]),
            "mos": scores.get(item["id"]),
        }
        for item in pool
    ]
    return quality_thresholds(rows, language=language)


async def build_emotion_reference(
    ctx: RunContext, *, extractor: str, language: str, wants: list[str] | None = None
) -> dict[str, Any]:
    """Synthesize, measure and store the reference. Idempotent: clips on disk are not re-bought."""

    config, state = ctx.config, ctx.state
    base_id = state["design"]["base_reference_id"]
    wants = list(wants or [])
    header = {
        "kind": GATE_KIND,
        "extractor": extractor,
        "base_reference_id": base_id,
        "language": language,
        "thresholds_from": THRESHOLDS_FROM,
        "quality_wants": wants,
    }
    if ctx.deps.emotion_features is None:
        return _disable(ctx, header, "특성 추출기가 조립되지 않았다")
    lines = neutral_pool_lines(ctx, language)
    if not lines:
        return _disable(ctx, header, f"중립 문장 자산이 없다 (assets/neutral-pool-{language}.json)")

    # One folder per base: a promoted base must not be judged against the old base's takes.
    base_key = hashlib.sha1(js_str(base_id).encode("utf-8")).hexdigest()[:12]  # noqa: S324
    out_dir = Path(ctx.run_dir) / "emotion-gate" / "reference" / base_key
    work_dir = Path(work_directory(ctx.run_dir, "emotion-loop", "emotion-gate", "reference"))
    neutral_cues = list(cues_for_attempt("neutral", 0))
    pool: list[dict[str, Any]] = [
        {"id": f"pool-{index:03d}", "text": text} for index, text in enumerate(lines)
    ]

    ctx.log(
        f"문헌 감정 게이트 기준 짓기: 중립 풀 {len(pool)}클립 (base {base_id}, 추출기 {extractor})"
    )
    bought = 0
    for item in pool:
        mp3 = out_dir / "pool" / f"{item['id']}.mp3"
        item["mp3"] = mp3
        if mp3.exists():
            continue
        ensure_directory(mp3.parent)
        ctx.consume("tts_calls")
        await ctx.deps.fish.request_audio(
            endpoint=config["fish"]["tts_endpoint"],
            model=config["fish"]["model"],
            request=build_tts_request(
                config, text=annotate(item["text"], neutral_cues), reference_id=base_id
            ),
            output_path=str(mp3),
        )
        bought += 1
        if bought % SAVE_EVERY == 0:
            ctx.save()
            ctx.log(f"  기준 합성 {bought}회")
    ctx.save()

    clips = []
    for item in pool:
        wav = work_dir / "pool" / f"{item['id']}.wav"
        ensure_directory(wav.parent)
        if not wav.exists():
            await ctx.deps.ffmpeg.to_wav_16k_mono(str(item["mp3"]), str(wav))
        item["wav"] = str(wav)
        clips.append({"id": item["id"], "wav": str(wav)})
    features = await ctx.deps.emotion_features.measure(clips, extractor=extractor)

    pool_rows = [features.get(item["id"]) for item in pool]
    measured_pool = sum(1 for row in pool_rows if row)
    if measured_pool < MIN_POOL_CLIPS:
        return _disable(ctx, header, f"중립 풀에서 측정된 클립이 {measured_pool}개뿐이다")
    stats = pool_stats(pool_rows)
    thresholds = pool_thresholds(pool_rows, stats)
    if not thresholds:
        return _disable(ctx, header, "중립 풀에서 합격선을 잡지 못했다 (측정된 클립 부족)")

    quality = await measure_pool_quality(ctx, pool, language=language, wants=wants)

    state["emotion_gate"] = {
        **header,
        "neutral_pass_rate": NEUTRAL_PASS_RATE,
        "n_pool": measured_pool,
        "stats": stats,
        "thresholds": thresholds,
        # Content / naturalness pass marks from the same pool; a gate that could not be measured
        # on enough of it is absent and does not judge.
        "quality": quality,
        "reference_dir": ctx.rel(out_dir),
        "built_at": ctx.clock(),
    }
    for axis in GATED_AXES:
        marks = thresholds.get(axis)
        ctx.log(
            f"  {axis}: T(투영)={marks['projection']:+.3f} D(대비)={marks['contrast']:+.3f}"
            if marks
            else f"  {axis}: 합격선 없음 — 이 축은 판정하지 않는다"
        )
    for name in wants:
        marks = quality.get(name)
        ctx.log(f"  {name}: {marks}" if marks else f"  ⚠ {name}: 문턱 없음 — 판정하지 않는다")
    ctx.save()
    clean_work_directory(str(work_dir))
    return state["emotion_gate"]

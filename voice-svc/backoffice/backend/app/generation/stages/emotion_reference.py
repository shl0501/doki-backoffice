"""The literature emotion gate's per-speaker reference: neutral pool statistics + control marks.

Design: pipeline-design.md §3 "문헌 감정 게이트". Runs inside Stage 3, once the base the emotional
axes synthesize from is settled (after the neutral promotion), and again if that base changes.

    pool     every line of assets/neutral-pool-<language>.json with ``[calm]``   -> median / MAD
    control  the first CONTROL_LINES of those lines under each gated axis' cues   -> T / D per axis

Nothing here is tuned by hand: the pass marks are the control set's ``1 - CONTROL_FPR`` quantile.
The result lives in ``state.emotion_gate``; the audio stays under ``emotion-gate/reference/``.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.domain.voice._js import js_str, truthy
from app.domain.voice.emotion_map import annotate, cues_for_attempt
from app.domain.voice.literature_gate import (
    CONTROL_FPR,
    GATE_KIND,
    GATED_AXES,
    MIN_POOL_CLIPS,
    control_thresholds,
    pool_stats,
)
from app.domain.voice.pipeline_config import build_tts_request
from app.domain.voice.quality_gate import quality_thresholds
from app.generation.context import RunContext
from app.generation.workspace import clean_work_directory, ensure_directory, work_directory

CONTROL_LINES = 30
POOL_LINES_ESTIMATE = 150  # the ko asset; the dry-run plan quotes this
SAVE_EVERY = 10
LEADING_TAGS = re.compile(r"^\s*((?:\[[^\]]+\]\s*)+)")
TAG = re.compile(r"\[([^\]]+)\]")


def reference_tts_estimate() -> int:
    return POOL_LINES_ESTIMATE + CONTROL_LINES * len(GATED_AXES)


def leading_cues(line: Any) -> tuple[str, ...]:
    """The cue tags a script line starts with, in order (``()`` for a plain line)."""

    match = LEADING_TAGS.match(js_str(line))
    return tuple(tag.strip() for tag in TAG.findall(match.group(1))) if match else ()


def control_cue_sets(pools: Mapping[str, Any]) -> dict[str, list[list[str]]]:
    """Per gated axis, the distinct cue sets its script lines carry (first-seen order).

    The control set asks "does this cue alone, on a sentence with no emotional content, already
    read as another axis" — so it uses the cues the scripts will actually be sent with. An axis
    whose lines are all plain falls back to the first rung of its cue ladder.
    """

    out: dict[str, list[list[str]]] = {}
    for axis in GATED_AXES:
        seen: list[list[str]] = []
        for line in (pools.get("emotions") or {}).get(axis) or []:
            cues = list(leading_cues(line))
            if cues and cues not in seen:
                seen.append(cues)
        out[axis] = seen or [list(cues_for_attempt(axis, 0))]
    return out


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
    built = state.get("emotion_gate") or {}
    return (
        built.get("kind") == GATE_KIND
        and built.get("extractor") == extractor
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
    ctx: RunContext,
    *,
    extractor: str,
    language: str,
    pools: Mapping[str, Any],
    wants: list[str] | None = None,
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
    cue_sets = control_cue_sets(pools)

    plan: list[dict[str, Any]] = [
        {
            "id": f"pool-{index:03d}",
            "group": "pool",
            "axis": None,
            "text": text,
            "cues": neutral_cues,
        }
        for index, text in enumerate(lines)
    ]
    for axis in GATED_AXES:
        for index, text in enumerate(lines[:CONTROL_LINES]):
            cues = cue_sets[axis][index % len(cue_sets[axis])]
            plan.append(
                {
                    "id": f"control-{axis}-{index:03d}",
                    "group": "control",
                    "axis": axis,
                    "text": text,
                    "cues": cues,
                }
            )

    ctx.log(
        f"문헌 감정 게이트 기준 짓기: 중립 풀 {len(lines)} + 통제 "
        f"{len(plan) - len(lines)}클립 (base {base_id}, 추출기 {extractor})"
    )
    bought = 0
    for item in plan:
        mp3 = out_dir / item["group"] / f"{item['id']}.mp3"
        item["mp3"] = mp3
        if mp3.exists():
            continue
        ensure_directory(mp3.parent)
        ctx.consume("tts_calls")
        await ctx.deps.fish.request_audio(
            endpoint=config["fish"]["tts_endpoint"],
            model=config["fish"]["model"],
            request=build_tts_request(
                config, text=annotate(item["text"], item["cues"]), reference_id=base_id
            ),
            output_path=str(mp3),
        )
        bought += 1
        if bought % SAVE_EVERY == 0:
            ctx.save()
            ctx.log(f"  기준 합성 {bought}회")
    ctx.save()

    clips = []
    for item in plan:
        wav = work_dir / item["group"] / f"{item['id']}.wav"
        ensure_directory(wav.parent)
        if not wav.exists():
            await ctx.deps.ffmpeg.to_wav_16k_mono(str(item["mp3"]), str(wav))
        item["wav"] = str(wav)
        clips.append({"id": item["id"], "wav": str(wav)})
    features = await ctx.deps.emotion_features.measure(clips, extractor=extractor)

    pool_rows = [features.get(item["id"]) for item in plan if item["group"] == "pool"]
    measured_pool = sum(1 for row in pool_rows if row)
    if measured_pool < MIN_POOL_CLIPS:
        return _disable(ctx, header, f"중립 풀에서 측정된 클립이 {measured_pool}개뿐이다")
    stats = pool_stats(pool_rows)
    # A [calm] pool clip is a control for every axis; a cue clip is one for every axis but its own.
    control = [(item["axis"], features.get(item["id"])) for item in plan]
    thresholds = control_thresholds(control, stats)
    if not thresholds:
        return _disable(ctx, header, "통제셋에서 문턱을 잡지 못했다 (측정된 통제 클립 부족)")

    quality = await measure_pool_quality(
        ctx, [item for item in plan if item["group"] == "pool"], language=language, wants=wants
    )

    state["emotion_gate"] = {
        **header,
        "control_fpr": CONTROL_FPR,
        "n_pool": measured_pool,
        "n_control": sum(1 for axis, row in control if axis is not None and row),
        "control_cues": cue_sets,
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
            f"  {axis}: T(투영)={marks['projection']:+.3f} D(대비)={marks['contrast']:+.3f} "
            f"(통제 {marks['n_control']})"
            if marks
            else f"  {axis}: 문턱 없음 — 이 축은 판정하지 않는다"
        )
    for name in wants:
        marks = quality.get(name)
        ctx.log(f"  {name}: {marks}" if marks else f"  ⚠ {name}: 문턱 없음 — 판정하지 않는다")
    ctx.save()
    clean_work_directory(str(work_dir))
    return state["emotion_gate"]

"""Stage 3 — collect emotion takes, clone per axis, gate on a held-out script.

Source: voice-lab/generation/stages/30-emotion-loop.mjs. Design: pipeline-design.md §2-§4.
Neutral -> base promotion and the per-clip human review also run here.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.domain.voice._js import coalesce, js_str, prop, to_fixed, truthy, u16_slice
from app.domain.voice.clip_review import (
    effective_target_clips,
    needs_review,
    undecided_clip_ids,
    usable_clips,
)
from app.domain.voice.emotion_gate import (
    AXIS_GATE_MODE,
    THRESHOLDS_ARE_PROVISIONAL,
    clip_passes,
    judge_emotion,
    should_abandon_axis,
)
from app.domain.voice.emotion_map import (
    EMOTIONS,
    RETRY_LADDER,
    annotate,
    cues_for_attempt,
    sampling_for_attempt,
)
from app.domain.voice.ffmpeg_args import safe_file_id
from app.domain.voice.literature_gate import GATED_AXES, gate_record
from app.domain.voice.literature_gate import judge as judge_literature
from app.domain.voice.pipeline_config import build_tts_request, emotion_gate_settings
from app.domain.voice.promotion import (
    apply_promotion,
    complete_promotion,
    promotion_blocks_axis,
    promotion_mode,
)
from app.domain.voice.prosody_rules import expectation_for_text, judge_contour
from app.domain.voice.quality_gate import judge_mos, judge_transcript
from app.domain.voice.rebuild import emotion_clip_id, emotion_stage_dir
from app.domain.voice.registry import (
    MAX_ACTIVE_PER_EMOTION,
    add_model,
    mark_inactive,
    next_version,
    prune_candidates,
)
from app.domain.voice.stage_helpers import clone_title, total_seconds
from app.generation.context import RunContext
from app.generation.pipeline_defaults import DEFAULT_SCRIPT_LANGUAGE
from app.generation.stages.design_base import (
    StageError,
    build_centroid_and_reanchor,
    load_script_lines,
)
from app.generation.stages.emotion_reference import (
    build_emotion_reference,
    quality_wants,
    reference_is_current,
)
from app.generation.workspace import clean_work_directory, ensure_directory, work_directory

GATE_CLIP_LIMIT = 4
CLONE_MIN_CLIPS = 2
EMBEDDED_TAG = re.compile(r"\[[^\]]+\]")

PRUNE_REASON = f"활성 상한 {MAX_ACTIVE_PER_EMOTION} 초과 — compositeScore 최저로 자동 비활성"

CLIP_REVIEW_RESUME = (
    "CLI 재개: uv run voice-backoffice pipeline --resume={run_id} --clip-decisions=<decisions.json>"
)


def neutral_reference_key(text: Any) -> str:
    """Cache key of a sentence's neutral reference: a short readable prefix + a content hash.

    Not ``safe_file_id`` alone — that maps every non-ASCII character to ``_``, so all Korean
    sentences of 48+ characters shared ONE cached reference and the gate compared clips against
    the neutral take of a different sentence (every enforce axis read ``flat``).
    """

    digest = hashlib.sha1(js_str(text).encode("utf-8")).hexdigest()[:16]  # noqa: S324
    return f"{u16_slice(safe_file_id(text), 0, 16)}-{digest}"


class EmotionGate:
    """Target clip vs. a neutral take of the same sentence, from the same base speaker.

    The neutral reference is cached per sentence in memory and on disk
    (``emotion-gate/neutral/<key>.mp3``). The base id is read fresh each time: promotion swaps
    the base mid-loop.
    """

    def __init__(self, ctx: RunContext) -> None:
        self._ctx = ctx
        self._gate_dir = Path(ctx.run_dir) / "emotion-gate"
        self._work_dir = Path(work_directory(ctx.run_dir, "emotion-loop", "emotion-gate"))
        self._neutral_cues = cues_for_attempt("neutral", 0)
        self._cache: dict[Any, Any] = {}

    def _base_id(self) -> Any:
        return self._ctx.state["design"]["base_reference_id"]

    async def _neutral_features(self, text: Any) -> Any:
        if text in self._cache:
            return self._cache[text]
        ctx = self._ctx
        key = neutral_reference_key(text)
        mp3 = self._gate_dir / "neutral" / f"{key}.mp3"
        ensure_directory(self._gate_dir / "neutral")
        if not mp3.exists():
            ctx.consume("tts_calls")
            await ctx.deps.fish.request_audio(
                endpoint=ctx.config["fish"]["tts_endpoint"],
                model=ctx.config["fish"]["model"],
                request=build_tts_request(
                    ctx.config,
                    text=annotate(text, self._neutral_cues),
                    reference_id=self._base_id(),
                ),
                output_path=str(mp3),
            )
            ctx.log(f"  중립 기준본 생성: {key}")
        ensure_directory(self._work_dir / "neutral")
        wav = self._work_dir / "neutral" / f"{key}.wav"
        if not wav.exists():
            await ctx.deps.ffmpeg.to_wav_16k_mono(str(mp3), str(wav))
        rows = await ctx.deps.prosody.measure_contours([{"id": key, "wav": str(wav)}])
        features = rows.get(key)
        self._cache[text] = features
        return features

    async def judge(self, *, axis: str, clip_id: str, text: Any, wav: str) -> dict[str, Any]:
        neutral = await self._neutral_features(text)
        rows = await self._ctx.deps.prosody.measure_contours([{"id": clip_id, "wav": wav}])
        return judge_emotion(axis, rows.get(clip_id), neutral)


def _quality_note(verdicts: dict[str, Any]) -> str:
    return "".join(f" {name}={verdict['verdict']}" for name, verdict in verdicts.items())


class LiteratureGate:
    """Target clip vs. the base speaker's neutral pool (``state.emotion_gate``).

    No per-sentence reference: the clip is read as z-scores against the pool and judged on the
    axis' literature signature. The reference is built the first time a gated axis needs it and
    rebuilt when the base changed underneath it.
    """

    def __init__(
        self, ctx: RunContext, *, extractor: str, language: str, wants: list[str] | None = None
    ) -> None:
        self._ctx = ctx
        self._extractor = extractor
        self._language = language
        self._wants = list(wants or [])

    async def ensure_reference(self, load_pools: Any) -> bool:
        """True when this run has usable pass marks for the current base."""

        ctx = self._ctx
        if not reference_is_current(ctx.state, extractor=self._extractor, wants=self._wants):
            await build_emotion_reference(
                ctx,
                extractor=self._extractor,
                language=self._language,
                pools=await load_pools(),
                wants=self._wants,
            )
        return not truthy(ctx.state["emotion_gate"].get("disabled"))

    async def judge(self, *, axis: str, clip_id: str, text: Any, wav: str) -> dict[str, Any]:
        reference = self._ctx.state["emotion_gate"]
        features = await self._ctx.deps.emotion_features.measure(
            [{"id": clip_id, "wav": wav}], extractor=self._extractor
        )
        return judge_literature(
            axis, features.get(clip_id), reference.get("stats"), reference.get("thresholds")
        )

    async def judge_quality(
        self, *, clip_id: str, text: Any, wav: str, stop_on_fail: bool
    ) -> dict[str, Any]:
        """``{transcript?, mos?}`` verdicts against the pool's marks, transcript first.

        With ``stop_on_fail`` (enforce) a clip the transcript already failed is not scored for MOS.
        """

        marks = self._ctx.state["emotion_gate"].get("quality") or {}
        clip = [{"id": clip_id, "wav": wav, "text": text}]
        quality = self._ctx.deps.quality
        out: dict[str, Any] = {}
        if quality is None:
            return out
        if "transcript" in self._wants and marks.get("transcript"):
            heard = await quality.transcribe(clip, language=self._language)
            out["transcript"] = judge_transcript(
                text, heard.get(clip_id), marks["transcript"], language=self._language
            )
            if stop_on_fail and not out["transcript"]["passed"]:
                return out
        if "mos" in self._wants and marks.get("mos"):
            scores = await quality.mos(clip)
            out["mos"] = judge_mos(scores.get(clip_id), marks["mos"])
        return out


async def score_clips(
    ctx: RunContext,
    clips: list[dict[str, Any]],
    work_dir: str,
    profile_path: str,
    min_embed_seconds: float,
) -> dict[Any, float]:
    """Cosine of each clip against the base centroid profile. Empty when nothing survives."""

    prepared = (
        await ctx.deps.ffmpeg.prepare_for_embedding(
            clips, str(Path(work_dir) / "wav"), min_seconds=min_embed_seconds
        )
    )["prepared"]
    if not prepared:
        return {}
    embeddings = await ctx.deps.speaker.embed(prepared)
    profile = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    return ctx.deps.speaker.score_against_profile(embeddings, profile)["scores"]


def _write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def run(ctx: RunContext) -> dict[str, Any]:  # noqa: PLR0912, PLR0915 - one JS stage
    config, state = ctx.config, ctx.state
    loop = config["emotion_loop"]
    human_review = bool(coalesce(prop(loop, "human_review"), False))
    min_embed = config["embedding"]["min_clip_seconds_embed"]

    # Scripts come from emotion_script_lines (per language), snapshotted into the state the first
    # time this stage runs so a pause/resume keeps reading the same sentences (the pool cursor is
    # positional). Old states carry no language: they were all Korean.
    language = js_str(coalesce(state.get("language"), DEFAULT_SCRIPT_LANGUAGE))
    pools: dict[str, Any] | None = None

    async def load_pools() -> dict[str, Any]:
        nonlocal pools
        if pools is None:
            pools = await ctx.deps.scripts.pools(language)
        return pools

    if not truthy(state.get("scripts")):
        loaded = await load_pools()
        validation = list(loaded.get("validation") or [])
        if not validation:
            raise StageError(f"검증 대본이 없습니다 (language={language}).")
        state["scripts"] = {"language": language, "validation": validation, "taken_at": ctx.clock()}
        ctx.save()
    validation_lines = list(state["scripts"]["validation"])

    gate_settings = emotion_gate_settings(config)
    emotion_gate = EmotionGate(ctx) if gate_settings["enabled"] else None
    # kind=literature: the five axes with a literature signature are judged against the base's
    # neutral pool and blocked per gate_settings.mode; the rest stay on the arousal gate (observe).
    literature_gate = (
        LiteratureGate(
            ctx,
            extractor=gate_settings["extractor"],
            language=language,
            wants=quality_wants(gate_settings),
        )
        if gate_settings["enabled"] and gate_settings["kind"] == "literature"
        else None
    )
    if literature_gate is not None:
        ctx.log(
            f"문헌 감정 게이트 켜짐 — 추출기 {gate_settings['extractor']}, "
            f"모드 {gate_settings['mode']} ({', '.join(GATED_AXES)})"
        )
    elif emotion_gate is not None:
        ctx.log(
            f"감정 게이트 켜짐 — 문장마다 중립 기준본을 만든다 (cap {loop['per_emotion_tts_cap']})"
        )
        if THRESHOLDS_ARE_PROVISIONAL:
            ctx.log("  ⚠ 통과 임계는 잠정이다 — 출처는 사람 배우 반복짝 잡음 바닥으로 유효하지만")
            ctx.log("     영어 코퍼스 단일 출처다. 세 언어 생존·사람 청취 보정 전까지 잠정.")

    def abandon_axis(record: dict[str, Any], emotion: dict[str, Any], reason: str) -> None:
        record["abandoned"] = {"reason": reason, "at": ctx.clock()}
        ctx.log(f"⚠ {emotion['id']}({emotion['label_ko']}) 축을 접고 계속: {reason}")
        ctx.save()

    pending_review: list[str] = []

    for emotion in EMOTIONS:
        emotion_id = emotion["id"]
        # Neutral promotion checkpoint. An interrupted promotion leaves done=false and resumes
        # here; a non-neutral axis waits until the promotion is complete.
        if promotion_mode(config) == "neutral_clone" and not truthy(
            prop(prop(state["design"], "promotion"), "done")
        ):
            neutral = state["emotions"]["neutral"]
            if truthy(prop(neutral, "reference_id")) and truthy(
                prop(prop(neutral, "final_gate"), "passed")
            ):
                if not truthy(prop(state["design"], "promotion")):
                    apply_promotion(
                        state, neutral_reference_id=neutral["reference_id"], clock=ctx.clock
                    )
                    ctx.save()
                    source = prop(state["design"]["promotion"], "source")
                    ctx.log(
                        f"base 승격: {js_str(source)} → {neutral['reference_id']} (neutral 클론)"
                    )
                await build_centroid_and_reanchor(
                    ctx, load_script_lines(ctx), centroid_dir_name="centroid-promoted"
                )
                complete_promotion(state)
                ctx.save()
                ctx.log(
                    "승격 완료 — 이후 축은 "
                    f"T_op(final)={to_fixed(state['design']['t_op_final'], 4)}, "
                    "승격된 centroid 기준"
                )
            elif promotion_blocks_axis(state, config, emotion_id):
                break

        # Re-read the anchor per axis: promotion swaps it mid-loop.
        t_op = state["design"]["t_op_final"]
        profile_path = ctx.abs(state["design"]["centroid_path"])
        base_id = state["design"]["base_reference_id"]

        existing = state["emotions"][emotion_id]
        if truthy(prop(existing, "reference_id")) and truthy(
            prop(prop(existing, "final_gate"), "passed")
        ):
            continue

        record = state["emotions"].get(emotion_id)
        if record is None:
            record = state["emotions"][emotion_id] = {
                "passed_clips": [],
                "attempts": [],
                "tts_used": 0,
                "reference_id": None,
                "final_gate": None,
            }
        # Snapshot this axis's pool once (a rebuilt axis is a fresh record, so it re-snapshots).
        if not truthy(record.get("script_pool")):
            loaded = await load_pools()
            lines = list((loaded.get("emotions") or {}).get(emotion_id) or [])
            if not lines:
                raise StageError(f"감정 대본에 {emotion_id} 줄이 없습니다 (language={language}).")
            record["script_pool"] = {"language": language, "lines": lines, "taken_at": ctx.clock()}
            ctx.save()
        pool = list(record["script_pool"]["lines"])
        generation = coalesce(prop(record, "generation"), 1)
        stage_dir = Path(emotion_stage_dir(ctx.run_dir, emotion_id, generation))
        if generation > 1:
            ctx.log(f"{emotion_id} {generation}세대 재생성 — 산출물은 g{generation}/에 쌓인다")
        gate_mode = AXIS_GATE_MODE.get(emotion_id, "observe")
        axis_gate: Any = emotion_gate
        # The reference is (re)built here, after any promotion: its base is this axis' base.
        # Neutral is collected before the reference exists (it may become the base), so it is
        # judged by neither the literature gate nor the quality gates.
        reference_ready = (
            literature_gate is not None
            and emotion_id != "neutral"
            and await literature_gate.ensure_reference(load_pools)
        )
        if (
            reference_ready
            and emotion_id in GATED_AXES
            and truthy(prop(state["emotion_gate"]["thresholds"], emotion_id))
        ):
            axis_gate = literature_gate
            gate_mode = gate_settings["mode"]
        quality_on = reference_ready and truthy(state["emotion_gate"].get("quality"))
        quality_blocks = gate_settings["mode"] == "enforce"
        if axis_gate is not None and gate_mode != "off":
            kind = "문헌" if axis_gate is literature_gate else "각성"
            ctx.log(f"{emotion_id} 감정 게이트({kind}) 모드: {gate_mode}")
        if record.get("reclone_left") is None:
            record["reclone_left"] = loop["reclone_retries"]
        if record.get("excluded") is None:
            record["excluded"] = []
        record.pop("abandoned", None)

        # --- 3a. collect passing clips ---
        abandoned = False
        slot = len(record["passed_clips"])
        line_cursor = len(record["attempts"])
        while (
            len(usable_clips(record)) < effective_target_clips(record, loop)
            or total_seconds(usable_clips(record)) < loop["target_seconds"]
        ) and record["tts_used"] < loop["per_emotion_tts_cap"]:
            passed = False
            for attempt in range(len(RETRY_LADDER)):
                if record["tts_used"] >= loop["per_emotion_tts_cap"]:
                    break
                sampling = sampling_for_attempt(attempt)
                if sampling["next_line"]:
                    line_cursor += 1
                pool_index = line_cursor % len(pool)
                line = pool[pool_index]
                # The line goes to TTS exactly as written — its cue tags (if any) were attached by
                # the author, never here. The judged and transcribed text is the tag-free remainder.
                # One minimum for every line: loop.min_clip_seconds.
                min_clip_seconds = loop["min_clip_seconds"]
                cues = [tag.strip() for tag in EMBEDDED_TAG.findall(js_str(line))]
                cues = [cue[1:-1].strip() for cue in cues]
                plain_line = EMBEDDED_TAG.sub("", js_str(line)).strip()
                tts_text = js_str(line)
                clip_id = emotion_clip_id(emotion_id, generation, slot, attempt)
                output_path = stage_dir / "clips" / f"{clip_id}.mp3"
                ensure_directory(stage_dir / "clips")

                if not output_path.exists():
                    ctx.consume("tts_calls")
                    record["tts_used"] += 1
                    await ctx.deps.fish.request_audio(
                        endpoint=config["fish"]["tts_endpoint"],
                        model=config["fish"]["model"],
                        request=build_tts_request(
                            config,
                            text=tts_text,
                            temperature=sampling["temperature"],
                            top_p=sampling["top_p"],
                            reference_id=base_id,
                        ),
                        output_path=str(output_path),
                    )

                duration = await ctx.deps.ffmpeg.duration_seconds(str(output_path))
                scoring_dir = work_directory(
                    ctx.run_dir,
                    "emotion-loop",
                    emotion_id,
                    f"g{js_str(generation)}",
                    "scoring",
                    clip_id,
                )
                scores = await score_clips(
                    ctx,
                    [{"id": clip_id, "source": str(output_path)}],
                    scoring_dir,
                    profile_path,
                    min_embed,
                )
                cosine = scores.get(clip_id)
                speaker_ok = (
                    cosine is not None
                    and cosine >= t_op
                    and duration is not None
                    and duration >= min_clip_seconds
                )
                # Intonation gate, only for clips the speaker gate passed.
                prosody: dict[str, Any] = {"passed": True, "verdict": "skipped"}
                if speaker_ok:
                    prosody = await ctx.deps.prosody.prosody_gate(
                        {
                            "id": clip_id,
                            "wav": str(Path(scoring_dir) / "wav" / f"{clip_id}.wav"),
                            "text": plain_line,
                        }
                    )
                # Emotion gate: the axis' literature signature against the neutral pool, or (arousal
                # gate) acoustic distance from the neutral take of the same sentence.
                emotion_verdict: dict[str, Any] = {"passed": True, "verdict": "skipped"}
                if (
                    speaker_ok
                    and prosody["passed"]
                    and axis_gate is not None
                    and gate_mode != "off"
                ):
                    emotion_verdict = await axis_gate.judge(
                        axis=emotion_id,
                        clip_id=clip_id,
                        text=plain_line,
                        wav=str(Path(scoring_dir) / "wav" / f"{clip_id}.wav"),
                    )
                # observe axes pass even when flat: the verdict is recorded, only enforce blocks.
                ok = clip_passes(
                    speaker_ok=speaker_ok,
                    prosody_ok=prosody["passed"],
                    gate_mode=gate_mode,
                    emotion_ok=emotion_verdict["passed"],
                )
                # Content and naturalness, on clips that got this far (the expensive checks last).
                quality_verdicts: dict[str, Any] = {}
                if ok and quality_on:
                    quality_verdicts = await literature_gate.judge_quality(
                        clip_id=clip_id,
                        text=plain_line,
                        wav=str(Path(scoring_dir) / "wav" / f"{clip_id}.wav"),
                        stop_on_fail=quality_blocks,
                    )
                    if quality_blocks and not all(v["passed"] for v in quality_verdicts.values()):
                        ok = False
                # The arousal gate has no single number; the literature gate's is its projection.
                delta = coalesce(prop(emotion_verdict, "projection"), None)
                gate_detail = gate_record(emotion_verdict)
                record["attempts"].append(
                    {
                        "clip": clip_id,
                        "slot": slot,
                        "attempt": attempt,
                        "cues": cues,
                        "cosine": cosine if cosine is not None else None,
                        "duration_s": duration,
                        "prosody": coalesce(prop(prosody, "verdict"), None),
                        "prosody_delta_st": coalesce(prop(prosody, "final_delta_st"), None),
                        "emotion": coalesce(prop(emotion_verdict, "verdict"), None),
                        "emotion_delta": delta,
                        # Per-metric deltas vs the neutral reference — the calibration sample
                        # (approved vs rejected clips) for re-deriving the gate thresholds.
                        "emotion_cues": coalesce(prop(emotion_verdict, "cues"), None),
                        # Literature gate only: projection/contrast against their pass marks.
                        "emotion_gate": gate_detail,
                        # {passed, verdict, miss, ins, …} / {passed, verdict, mos, min}; absent
                        # when the gate is off or the clip fell at an earlier gate.
                        "transcript": quality_verdicts.get("transcript"),
                        "mos": quality_verdicts.get("mos"),
                        "passed": ok,
                    }
                )
                ctx.log(
                    f"{emotion_id} slot {slot} attempt {attempt}: "
                    f"cosine={to_fixed(cosine, 4) if cosine is not None else 'n/a'} "
                    f"dur={to_fixed(duration, 1) if duration is not None else '?'}s "
                    f"prosody={coalesce(prop(prosody, 'verdict'), '-')} "
                    f"emotion={js_str(emotion_verdict['verdict'])}"
                    f"{f'({js_str(delta)})' if delta is not None else ''}"
                    f"{_quality_note(quality_verdicts)} "
                    f"→ {'PASS' if ok else 'fail'}"
                )
                if ok:
                    record["passed_clips"].append(
                        {
                            "id": clip_id,
                            "path": ctx.rel(output_path),
                            "text": tts_text,
                            "plain_text": plain_line,
                            "cosine": cosine,
                            "duration_s": duration,
                            "emotion": coalesce(prop(emotion_verdict, "verdict"), None),
                            "emotion_cues": coalesce(prop(emotion_verdict, "cues"), None),
                            "emotion_gate": gate_detail,
                            "transcript": quality_verdicts.get("transcript"),
                            "mos": quality_verdicts.get("mos"),
                            "prosody": coalesce(prop(prosody, "verdict"), None),
                        }
                    )
                    passed = True
                ctx.save()
                clean_work_directory(scoring_dir)
                if ok:
                    break
            slot += 1
            line_cursor += 1
            if not passed and record["tts_used"] >= loop["per_emotion_tts_cap"]:
                break
            # An enforce axis whose flat share crosses the bar stops collecting.
            if (
                axis_gate is not None
                and gate_mode == "enforce"
                and should_abandon_axis(
                    [{"verdict": entry["emotion"]} for entry in record["attempts"]]
                )
            ):
                abandon_axis(
                    record,
                    emotion,
                    "감정 게이트 flat 비율 초과 — 대본(cue·텍스트)이 감정을 끌어내지 못한다"
                    if axis_gate is literature_gate
                    else "감정 게이트 flat 비율 초과 — cue가 감정을 끌어내지 못한다",
                )
                abandoned = True
                break
        if abandoned:
            continue

        usable = usable_clips(record)
        if len(usable) < CLONE_MIN_CLIPS:
            abandon_axis(
                record,
                emotion,
                f"쓸 수 있는 클립 {len(usable)}개뿐 (cap={loop['per_emotion_tts_cap']} 소진) "
                "— T_op·cue 사다리·재료를 검토해야 한다",
            )
            continue
        if len(usable) < effective_target_clips(record, loop):
            target = effective_target_clips(record, loop)
            ctx.log(
                f"경고: {emotion_id} 쓸 수 있는 클립 "
                f"{len(usable)}/{target} (캡 도달) — 있는 클립으로 진행"
            )

        # --- review gate: undecided clips hold the clone back until a human answers ---
        if human_review and needs_review(record):
            pending_review.append(emotion_id)
            ctx.log(
                f"{emotion_id}: 검토 대기 클립 {len(undecided_clip_ids(record))}개 "
                "— 클론 전 사람 확인 필요"
            )
            continue

        # --- 3b. emotion clone + final gate (a failure re-clones without the worst clip) ---
        while not truthy(prop(record.get("final_gate"), "passed")):
            if not truthy(record.get("reference_id")):
                approved = (
                    set(coalesce(prop(prop(record, "review"), "approved"), []))
                    if human_review
                    else None
                )
                ranked = sorted(
                    [
                        clip
                        for clip in record["passed_clips"]
                        if clip["id"] not in record["excluded"]
                        and (approved is None or clip["id"] in approved)
                    ],
                    key=lambda clip: -clip["cosine"],
                )
                selection: list[dict[str, Any]] = []
                seconds = 0.0
                for clip in ranked:
                    if seconds >= loop["clone_max_seconds"]:
                        break
                    selection.append(clip)
                    seconds += clip["duration_s"]
                if len(selection) < CLONE_MIN_CLIPS:
                    abandon_axis(
                        record, emotion, "클론에 쓸 클립이 부족하다 (제외 누적 후 2개 미만)"
                    )
                    abandoned = True
                    break
                ctx.consume("model_creates")
                registry = await ctx.deps.registry.load(config)
                if record.get("pending_version") is None:
                    record["pending_version"] = next_version(registry, emotion_id)
                title = clone_title(config, emotion, record["pending_version"])
                cover_image_path = stage_dir / "cover.png"
                await ctx.deps.ffmpeg.make_cover_image(
                    text=emotion["title_ko"],
                    color=emotion["cover_color"],
                    output_path=str(cover_image_path),
                )
                model = await ctx.deps.fish.create_clone_model(
                    title=title,
                    visibility=coalesce(prop(loop, "visibility"), "private"),
                    cover_image_path=str(cover_image_path),
                    clips=[
                        {
                            "path": ctx.abs(clip["path"]),
                            "text": coalesce(prop(clip, "plain_text"), clip["text"]),
                        }
                        for clip in selection
                    ],
                )
                record["reference_id"] = model["reference_id"]
                record["clone_clips"] = [clip["id"] for clip in selection]
                ctx.log(
                    f"{emotion_id} 클론 등록: {model['reference_id']} "
                    f"(클립 {len(selection)}개, {to_fixed(seconds, 0)}s)"
                )
                ctx.save()

            gate_dir = Path(ensure_directory(stage_dir / "gate" / record["reference_id"]))
            gate_work_dir = work_directory(
                ctx.run_dir,
                "emotion-loop",
                emotion_id,
                f"g{js_str(generation)}",
                "gate",
                record["reference_id"],
            )
            gate_clips = []
            primary_cues = emotion["cue_ladder"][0]
            for index in range(min(GATE_CLIP_LIMIT, len(validation_lines))):
                output_path = gate_dir / f"gate-{index}.mp3"
                gate_clips.append({"id": f"gate-{index}", "source": str(output_path)})
                if output_path.exists():
                    continue
                ctx.consume("tts_calls")
                await ctx.deps.fish.request_audio(
                    endpoint=config["fish"]["tts_endpoint"],
                    model=config["fish"]["model"],
                    request=build_tts_request(
                        config,
                        text=annotate(validation_lines[index], primary_cues),
                        reference_id=record["reference_id"],
                    ),
                    output_path=str(output_path),
                )
                ctx.save()
            scores = await score_clips(ctx, gate_clips, gate_work_dir, profile_path, min_embed)
            values = list(scores.values())
            mean = sum(values) / len(values) if values else float("nan")
            minimum = min(values) if values else float("inf")
            gate_wav_dir = Path(gate_work_dir) / "wav"
            gate_contours = await ctx.deps.prosody.measure_contours(
                [
                    {"id": clip["id"], "wav": str(gate_wav_dir / f"{clip['id']}.wav")}
                    for clip in gate_clips
                ]
            )
            prosody_violations = 0
            for index in range(len(gate_clips)):
                contour = gate_contours.get(f"gate-{index}")
                if not truthy(prop(contour, "ok")):
                    continue
                if (
                    judge_contour(
                        expectation_for_text(validation_lines[index]),
                        contour.get("contour"),
                        contour.get("final_delta_st"),
                    )
                    == "violation"
                ):
                    prosody_violations += 1
            passed = (
                len(values) >= CLONE_MIN_CLIPS
                and mean >= t_op
                and minimum >= t_op - loop["final_gate_min_delta"]
                and prosody_violations == 0
            )
            record["final_gate"] = {
                "passed": passed,
                "mean": mean,
                "min": minimum,
                "prosody_violations": prosody_violations,
                "scores": scores,
                "reference_id": record["reference_id"],
            }
            ctx.log(
                f"{emotion_id} 최종 게이트: mean={to_fixed(mean, 4)} min={to_fixed(minimum, 4)} "
                f"prosody_violations={prosody_violations} → {'PASS' if passed else 'FAIL'}"
            )
            ctx.save()

            if passed:
                registry = await ctx.deps.registry.load(config)
                add_model(
                    registry,
                    emotion_id,
                    {
                        "version": record["pending_version"],
                        "reference_id": record["reference_id"],
                        "title": clone_title(config, emotion, record["pending_version"]),
                        "gate": {
                            "mean": mean,
                            "min": minimum,
                            "prosody_violations": prosody_violations,
                        },
                    },
                    clock=ctx.clock,
                )
                # Trim actives past the cap, never the model just added and never one the
                # product is serving. Deleting on Fish is a separate operational command.
                protected_ids = await ctx.deps.registry.protected_reference_ids()
                for model in prune_candidates(
                    registry, emotion_id, protected_id=record["reference_id"]
                ):
                    if model["reference_id"] in protected_ids:
                        continue
                    mark_inactive(
                        registry,
                        emotion_id,
                        model["reference_id"],
                        PRUNE_REASON,
                        clock=ctx.clock,
                    )
                    ctx.log(
                        f"{emotion_id} 레지스트리 프루닝: "
                        f"v{js_str(model['version'])}({model['reference_id']}) 비활성"
                    )
                await ctx.deps.registry.save(registry, config)
            else:
                if record["reclone_left"] <= 0:
                    abandon_axis(
                        record,
                        emotion,
                        f"최종 게이트 실패 (mean={to_fixed(mean, 4)}, min={to_fixed(minimum, 4)}, "
                        f"prosody={prosody_violations}, T_op={to_fixed(t_op, 4)}) · 재클론 소진. "
                        f"실패 클론 {record['reference_id']}는 계정에 남아 있다",
                    )
                    abandoned = True
                    break
                record["reclone_left"] -= 1
                # Remove the failed clone from the account, drop the weakest clip, re-clone.
                try:
                    await ctx.deps.fish.delete_voice_model(reference_id=record["reference_id"])
                    ctx.log(f"{emotion_id} 게이트 실패 클론 삭제: {record['reference_id']}")
                except Exception as error:  # noqa: BLE001 - the JS only logged here too
                    ctx.log(
                        f"실패 클론 삭제 불가({error}) — 수동 정리 필요: {record['reference_id']}"
                    )
                lowest = sorted(
                    [
                        clip
                        for clip in record["passed_clips"]
                        if clip["id"] in record["clone_clips"]
                    ],
                    key=lambda clip: clip["cosine"],
                )[0]
                record["excluded"].append(lowest["id"])
                ctx.log(f"{emotion_id} 재클론: {lowest['id']} 제외 후 재시도")
                record["reference_id"] = None
                record["final_gate"] = None
                ctx.save()
        if abandoned:
            continue

        # The gate clips become this axis' centroid, used by finalize's 8x8 matrix.
        gate_dir = stage_dir / "gate" / record["reference_id"]
        gate_work_dir = work_directory(
            ctx.run_dir,
            "emotion-loop",
            emotion_id,
            f"g{js_str(generation)}",
            "gate",
            record["reference_id"],
        )
        prepared = (
            await ctx.deps.ffmpeg.prepare_for_embedding(
                [
                    {"id": f"gate-{index}", "source": str(gate_dir / f"gate-{index}.mp3")}
                    for index in range(min(GATE_CLIP_LIMIT, len(validation_lines)))
                ],
                str(Path(gate_work_dir) / "wav"),
                min_seconds=min_embed,
            )
        )["prepared"]
        embeddings = await ctx.deps.speaker.embed(prepared)
        centroid = ctx.deps.speaker.build_centroid(embeddings)
        centroid_path = gate_dir / "emotion-centroid.json"
        _write_json(centroid_path, centroid)
        record["centroid_path"] = ctx.rel(centroid_path)
        record["centroid"] = centroid["centroid"]
        ctx.save()
        clean_work_directory(
            work_directory(ctx.run_dir, "emotion-loop", emotion_id, f"g{js_str(generation)}")
        )

    # Axes waiting for a human stop the run: the backoffice job screen listens to the clips,
    # decides approve/reject/resample and resumes with review.decisions.
    if pending_review:
        state["review"] = {
            "stage": "clips",
            "pending": pending_review,
            "requested_at": ctx.clock(),
        }
        state["status"] = "awaiting_user"
        state["note"] = "\n".join(
            [
                f"클립 검토 대기: {', '.join(pending_review)}",
                "백오피스 생성 잡 화면에서 축별 클립을 듣고 승인/제외"
                "(필요하면 추가 샘플링)를 정한 뒤 재개하세요.",
                CLIP_REVIEW_RESUME.format(run_id=state["run_id"]),
            ]
        )
        ctx.log(state["note"])
        return ctx.save()

    # finalize needs all seven axes. An abandoned axis stops the run with needs_attention.
    abandoned_axes = [
        emotion
        for emotion in EMOTIONS
        if truthy(prop(state["emotions"].get(emotion["id"]), "abandoned"))
        and not truthy(prop(prop(state["emotions"].get(emotion["id"]), "final_gate"), "passed"))
    ]
    if abandoned_axes:
        names = ", ".join(emotion["id"] for emotion in abandoned_axes)
        state["status"] = "needs_attention"
        state["note"] = (
            f"접힌 축: {names} — 사유는 state.emotions.<축>.abandoned. "
            "재료·정의를 손본 뒤 --resume으로 재개하면 접힌 축만 다시 시도한다."
        )
        ctx.log(f"⚠ {len(abandoned_axes)}개 축이 접혔다: {names}")
        return ctx.save()

    state["stage"] = "finalize"
    saved = ctx.save()
    clean_work_directory(work_directory(ctx.run_dir, "emotion-loop"))
    return saved


__all__ = ["EmotionGate", "run", "score_clips"]

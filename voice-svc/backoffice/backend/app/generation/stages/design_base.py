"""Stage 2 — voice design, candidate pick, base clone, base embedding profile, JA->KO re-anchor.

Source: voice-lab/generation/stages/20-design-base.mjs. Design: pipeline-design.md §2.

Note on the inline-reference path: :func:`app.clients.fish.tts_inline_reference` encodes the
request with msgpack, which is not in the project's dependencies yet. Without it the call raises
and this stage takes exactly the same fallback the JS took when Fish refused an inline
reference — a throwaway bootstrap clone, costing one extra ``model_creates`` — so a real run
still completes. Adding ``msgpack`` to the ``ml`` extra restores the cheaper path.
"""

import json
from pathlib import Path
from typing import Any

from app.domain.voice._js import UNDEFINED, coalesce, is_nullish, js_str, prop, to_fixed, truthy
from app.domain.voice.pipeline_config import build_tts_request
from app.domain.voice.thresholds import reanchor_threshold
from app.generation.context import RunContext
from app.generation.workspace import clean_work_directory, ensure_directory, work_directory

RESUME_HINT = "재개: uv run voice-backoffice pipeline --resume={run_id} --select-candidate=<번호>"


class StageError(RuntimeError):
    """A stage refused to continue (the message becomes the job note)."""


def load_script_lines(ctx: RunContext) -> list[str]:
    """Voice 언어별 base 대본을 고르며, 매핑이 없으면 기존 ``script_file``을 쓴다."""

    base = ctx.config["base"]
    script_file = base.get("script_file_by_voice_language", {}).get(
        ctx.state.get("language"), base["script_file"]
    )
    path = ctx.resource(script_file)
    lines = [line.strip() for line in path.read_text(encoding="utf-8").split("\n")]
    lines = [line for line in lines if line]
    if len(lines) < 4:
        raise StageError(f"base 대본 줄이 부족합니다: {path}")
    return lines


def _write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


async def run(ctx: RunContext) -> dict[str, Any]:  # noqa: PLR0912, PLR0915 - one JS stage
    config, state = ctx.config, ctx.state
    design_config = config["voice_design"]
    stage_dir = Path(ctx.run_dir) / "design"
    work_dir = work_directory(ctx.run_dir, "design-base")

    if prop(prop(state, "design"), "t_op_final") is not UNDEFINED:
        ctx.log("design-base 이미 완료 — 건너뜀")
        state["stage"] = "emotion-loop"
        saved = ctx.save()
        clean_work_directory(work_dir)
        return saved

    # An existing base: build its centroid and re-anchor, no design and no clone.
    if truthy(prop(config["base"], "reference_id")):
        if state.get("design") is None:
            state["design"] = {"rounds": 0, "candidates": None, "selected": None}
        if not truthy(prop(state["design"], "base_reference_id")):
            state["design"]["base_reference_id"] = config["base"]["reference_id"]
            state["design"]["skipped_design"] = True
            ctx.log(
                f"기존 보이스를 base로 사용: {config['base']['reference_id']} (voice-design 건너뜀)"
            )
            ctx.save()
        return await build_centroid_and_reanchor(ctx, load_script_lines(ctx))

    if not str(design_config["instruction"]).strip():
        raise StageError(
            "설정 파일의 voice_design.instruction이 비어 있습니다. "
            "원하는 목소리를 텍스트로 설명해 주세요."
        )

    if state.get("design") is None:
        state["design"] = {"rounds": 0, "candidates": None, "selected": None}
    design = state["design"]
    script_lines = load_script_lines(ctx)

    # 1) voice-design candidates. Audio lands in the run folder; state records the paths.
    if not truthy(prop(design, "candidates")):
        ctx.consume("voice_design_requests")
        design["rounds"] = design["rounds"] + 1
        reference_text = next(
            (line for line in script_lines if len(line) <= 150), script_lines[0][:150]
        )
        ctx.log(f"voice-design 호출 (round {design['rounds']}, n={design_config['n']})")
        seed = prop(design_config, "seed")
        candidates = await ctx.deps.fish.request_voice_design(
            endpoint=config["fish"]["voice_design_endpoint"],
            instruction=design_config["instruction"],
            reference_text=reference_text,
            language=design_config.get("language_by_voice_language", {}).get(
                state.get("language"), design_config["language"]
            ),
            n=design_config["n"],
            seed=None if seed is UNDEFINED else seed + design["rounds"] - 1,
        )
        saved_candidates = []
        for index, candidate in enumerate(candidates):
            # Always ``.wav``; ffmpeg identifies the real container from the bytes.
            path = (
                stage_dir / "candidates" / f"round-{design['rounds']}" / f"cand-{index}.wav"
            )
            ctx.deps.ffmpeg.save_base64_audio(prop(candidate, "audio_base64"), str(path))
            saved_candidates.append(
                {
                    "index": index,
                    "id": js_str(coalesce(prop(candidate, "id"), str(index))),
                    "path": ctx.rel(path),
                    "text": coalesce(prop(candidate, "text"), reference_text),
                    "duration_ms": coalesce(prop(candidate, "duration_ms"), None),
                }
            )
        design["candidates"] = saved_candidates
        ctx.save()

    # 2) Pick a candidate: --select-candidate=<n>, --auto-select (most central), or stop.
    if is_nullish(prop(design, "selected")):
        if ctx.select_candidate is not UNDEFINED and ctx.select_candidate is not None:
            chosen = int(ctx.select_candidate)
            if not any(c["index"] == chosen for c in design["candidates"]):
                raise StageError(
                    f"--select-candidate={ctx.select_candidate} 에 해당하는 후보가 없습니다."
                )
            design["selected"] = chosen
            ctx.log(f"후보 {chosen} 선택됨 (수동)")
        elif ctx.auto_select:
            candidate_work_dir = work_directory(ctx.run_dir, "design-base", "candidates")
            prepared = (
                await ctx.deps.ffmpeg.prepare_for_embedding(
                    [
                        {"id": f"cand-{c['index']}", "source": ctx.abs(c["path"])}
                        for c in design["candidates"]
                    ],
                    str(Path(candidate_work_dir) / "wav"),
                    min_seconds=config["embedding"]["min_clip_seconds_embed"],
                )
            )["prepared"]
            if not prepared:
                raise StageError("모든 후보가 임베딩 최소 길이에 미달합니다.")
            embeddings = await ctx.deps.speaker.embed(prepared)
            centroid = ctx.deps.speaker.build_centroid(embeddings)
            best = sorted(
                centroid["to_centroid_by_id"].items(), key=lambda entry: -entry[1]
            )[0]
            design["selected"] = int(str(best[0]).replace("cand-", ""))
            ctx.log(f"후보 {design['selected']} 선택됨 (자동, 중심성 {to_fixed(best[1], 4)})")
        else:
            state["status"] = "awaiting_user"
            state["note"] = "\n".join(
                [
                    "voice-design 후보를 사람이 확인할 차례입니다.",
                    *(f"  후보 {c['index']}: {c['path']}" for c in design["candidates"]),
                    RESUME_HINT.format(run_id=state["run_id"]),
                    "자동 선택: --auto-select",
                ]
            )
            ctx.log(state["note"])
            return ctx.save()
        state["status"] = "running"
        state["note"] = None
        ctx.save()
        clean_work_directory(work_directory(ctx.run_dir, "design-base", "candidates"))

    selected = next(c for c in design["candidates"] if c["index"] == design["selected"])

    # 3) Base clips from the pick as an inline reference; a refusal falls back to a temp clone.
    clips_dir = Path(ensure_directory(stage_dir / "base-clips"))
    clip_texts = []
    for index in range(config["base"]["clip_count"]):
        parts = [
            script_lines[
                (index * config["base"]["lines_per_clip"] + offset) % len(script_lines)
            ]
            for offset in range(config["base"]["lines_per_clip"])
        ]
        clip_texts.append(" ".join(parts))

    base_clips = []
    for index, text in enumerate(clip_texts):
        output_path = clips_dir / f"clip-{index:02d}.mp3"
        base_clips.append({"path": str(output_path), "text": text})
        if output_path.exists():
            continue

        ctx.consume("tts_calls")
        request = build_tts_request(config, text=text)
        if prop(design, "inline_reference_ok") is False:
            # Two-pass path: the bootstrap clone made below is the reference.
            request["reference_id"] = design["bootstrap_reference_id"]
            await ctx.deps.fish.request_audio(
                endpoint=config["fish"]["tts_endpoint"],
                model=config["fish"]["model"],
                request=request,
                output_path=str(output_path),
            )
        else:
            try:
                await ctx.deps.fish.tts_inline_reference(
                    endpoint=config["fish"]["tts_endpoint"],
                    model=config["fish"]["model"],
                    request=request,
                    reference_path=ctx.abs(selected["path"]),
                    reference_text=selected["text"],
                    output_path=str(output_path),
                )
                design["inline_reference_ok"] = True
            except Exception as error:  # noqa: BLE001 - the JS caught everything here too
                if prop(design, "inline_reference_ok") is True:
                    raise  # a failure after one success is real
                reason = getattr(error, "status", None) or str(error)
                ctx.log(f"인라인 reference 실패({reason}) → 2-pass 부트스트랩으로 전환")
                ctx.consume("model_creates")
                bootstrap = await ctx.deps.fish.create_clone_model(
                    title=f"vp-bootstrap-{state['run_id']}",
                    clips=[
                        {"path": ctx.abs(selected["path"]), "text": selected["text"]}
                    ],
                )
                design["inline_reference_ok"] = False
                design["bootstrap_reference_id"] = bootstrap["reference_id"]
                ctx.save()
                request["reference_id"] = bootstrap["reference_id"]
                await ctx.deps.fish.request_audio(
                    endpoint=config["fish"]["tts_endpoint"],
                    model=config["fish"]["model"],
                    request=request,
                    output_path=str(output_path),
                )
        ctx.log(f"base 클립 {index + 1}/{len(clip_texts)}")
        ctx.save()

    # 4) Register the base clone.
    if not truthy(prop(design, "base_reference_id")):
        ctx.consume("model_creates")
        model = await ctx.deps.fish.create_clone_model(
            title=f"vp-base-{state['run_id']}", clips=base_clips
        )
        design["base_reference_id"] = model["reference_id"]
        ctx.log(f"base 클론 등록: {model['reference_id']} (state={js_str(model.get('state'))})")
        ctx.save()

    # 5) Base centroid and re-anchoring.
    return await build_centroid_and_reanchor(ctx, script_lines)


async def build_centroid_and_reanchor(
    ctx: RunContext, script_lines: list[str], *, centroid_dir_name: str = "centroid"
) -> dict[str, Any]:
    """Base centroid + JA->KO re-anchoring, settling ``t_op_final``.

    Three callers: the cloned base, an existing base (``config.base.reference_id``) and the
    neutral promotion in emotion-loop (``centroid-promoted``). The directory name splits both
    the output folder and the re-anchor diagnostics file.
    """

    config, state = ctx.config, ctx.state
    stage_dir = Path(ctx.run_dir) / "design"
    work_dir = work_directory(ctx.run_dir, "design-base", centroid_dir_name)

    centroid_dir = Path(ensure_directory(stage_dir / centroid_dir_name))
    centroid_clips = []
    for index in range(config["base"]["centroid_line_count"]):
        text = script_lines[index % len(script_lines)]
        output_path = centroid_dir / f"line-{index:02d}.mp3"
        centroid_clips.append({"id": f"centroid-{index}", "source": str(output_path)})
        if output_path.exists():
            continue
        ctx.consume("tts_calls")
        await ctx.deps.fish.request_audio(
            endpoint=config["fish"]["tts_endpoint"],
            model=config["fish"]["model"],
            request=build_tts_request(
                config, text=text, reference_id=state["design"]["base_reference_id"]
            ),
            output_path=str(output_path),
        )
        ctx.save()

    prepared = (
        await ctx.deps.ffmpeg.prepare_for_embedding(
            centroid_clips,
            str(Path(work_dir) / "wav"),
            min_seconds=config["embedding"]["min_clip_seconds_embed"],
        )
    )["prepared"]
    if len(prepared) < 2:
        raise StageError("centroid용 클립이 부족합니다 (2개 미만).")
    embeddings = await ctx.deps.speaker.embed(prepared)
    centroid_path = centroid_dir / "base-centroid.json"
    centroid = ctx.deps.speaker.build_centroid(embeddings)
    _write_json(centroid_path, centroid)

    reanchor = reanchor_threshold(
        t_op=state["calibration"]["t_op"],
        calibration=state["calibration"],
        ko_within=centroid["within_pairs"],
        reanchor_margin=config["base"]["reanchor_margin"],
        margin=config["calibration"]["margin"],
    )
    if not reanchor["ok"]:
        state["status"] = "failed"
        state["note"] = f"재앵커링 실패: {reanchor['reason']}"
        diagnostics_name = (
            "reanchor-diagnostics.json"
            if centroid_dir_name == "centroid"
            else f"reanchor-diagnostics.{centroid_dir_name}.json"
        )
        _write_json(
            stage_dir / diagnostics_name,
            {
                "reanchor": reanchor,
                "ko_within": centroid["within_pairs"],
                "calibration": state["calibration"],
            },
        )
        ctx.save()
        raise StageError(state["note"])

    design = state["design"]
    design["centroid_path"] = ctx.rel(centroid_path)
    design["ko_within"] = centroid["within_pairs"]
    design["reanchor"] = reanchor
    design["t_op_final"] = reanchor["t_op"]
    state["stage"] = "emotion-loop"
    ctx.log(
        f"base 프로필 완료. T_op(final)={to_fixed(reanchor['t_op'], 4)} ({reanchor['reason']})"
    )
    saved = ctx.save()
    clean_work_directory(work_directory(ctx.run_dir, "design-base"))
    return saved

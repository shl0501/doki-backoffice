"""The pipeline orchestrator: flags, the dry-run plan, and the four stages in order.

Source: voice-lab/generation/run-pipeline.mjs. Design: docs/generation/pipeline-design.md.

Flags (identical to the JS, except where noted)::

    --config=<set>              a set name resolved through the resources allowlist
                                (the JS took a free path)
    --dry-run                   print the call plan and the budget; no network, no writes
    --resume=<run-id>           continue where the run stopped
    --stage=<name>              run only that stage
    --select-candidate=<n> | --auto-select
    --run-id=<id>               id for a new run
    --base-reference-id=<id> [--voice-actor-name=<name>]
                                override the base of a new run; rejected with --resume
    --seed-calibration-from=<run-id>
    --rebuild-axis=<a,b> [--rebuild-mode=recollect|reclone]
    --clip-decisions=<path>     decisions JSON that releases a clip-review pause
    --voice-id=<uuid>           the ledger Voice (replaces the JS ``VOICE_ID`` env var)
"""

import contextlib
import copy
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice._js import (
    UNDEFINED,
    Clock,
    coalesce,
    js_str,
    prop,
    to_fixed,
    truthy,
    u16_slice,
    utc_now_iso,
)
from app.domain.voice.clip_review import apply_clip_decisions
from app.domain.voice.emotion_map import EMOTION_IDS
from app.domain.voice.languages import LANGUAGE_TAG
from app.domain.voice.literature_gate import GATED_AXES
from app.domain.voice.pipeline_config import (
    apply_base_override,
    calibration_language,
    emotion_gate_settings,
    validate_pipeline_config,
)
from app.domain.voice.rebuild import archive_emotion_record, prepare_reclone
from app.domain.voice.runtime_utils import format_run_id, parse_flags
from app.generation.context import RunContext
from app.generation.pipeline_defaults import DEFAULT_SCRIPT_LANGUAGE
from app.generation.ports import PipelineDeps
from app.generation.run_state import (
    STAGES,
    WorkRoot,
    create_state,
    resolve_config_set,
    state_config_path,
)
from app.generation.stages import STAGE_RUNNERS
from app.generation.stages.emotion_reference import reference_tts_estimate
from app.resources import DEFAULT_CONFIG_SET, VOICE_RESOURCES, config_path_for

GATE_LINES_PER_AXIS = 4
EMOTION_GATE_LINES = 10
ACCEPTANCE_CALLS_PER_AXIS = 36
STRESS_LINES_PER_AXIS = 12
INSTRUCTION_PREVIEW = 60
REBUILD_MODES = ("recollect", "reclone")


class PipelineError(RuntimeError):
    """A refusal the operator (or the job note) should read."""


def parse_argv(argv: Sequence[str]) -> dict[str, Any]:
    """``--key=value`` only; a bare argument is an error, as in the JS ``parseArgs``."""

    for arg in argv:
        if not arg.startswith("--"):
            raise PipelineError(f"알 수 없는 인자: {arg}")
    return parse_flags(argv)


def _language_flag(flags: Mapping[str, Any]) -> str | None:
    """``--language=<tag>`` — the run's script language; syntax-checked like ``voices.language``."""

    value = prop(flags, "language")
    if not truthy(value):
        return None
    text = js_str(value)
    if LANGUAGE_TAG.fullmatch(text) is None:
        raise PipelineError(f"--language 형식이 잘못되었습니다: {text} (ko·en·ja 같은 언어 태그)")
    return text


def load_config(set_name: str, *, resources_root: Path = VOICE_RESOURCES) -> dict[str, Any]:
    path = config_path_for(set_name, root=resources_root)
    return validate_pipeline_config(json.loads(path.read_text(encoding="utf-8")))


# -- dry run ---------------------------------------------------------------------------------


def dry_run_lines(config: Mapping[str, Any], base_override: Any = None) -> list[str]:
    """The plan text. Reproduces ``printDryRun`` line for line (the Task 0 goldens pin it)."""

    cal = config["calibration"]
    axes = len(EMOTION_IDS)
    loop = config["emotion_loop"]
    base = config["base"]
    cal_tts = cal["voice_count"] * axes * cal["lines_per_emotion"]
    uses_existing_base = truthy(prop(base, "reference_id"))
    uses_promotion = prop(base, "promotion") == "neutral_clone"
    design_tts = base["centroid_line_count"] + (0 if uses_existing_base else base["clip_count"])
    loop_min = loop["target_clips"] * axes
    loop_max = loop["per_emotion_tts_cap"] * axes
    gate_tts = GATE_LINES_PER_AXIS * axes
    # The emotion gate costs one neutral reference per sentence: up to 10 distinct sentences per
    # axis (the ko seed pool is 9; a bigger DB pool makes this estimate low — the real cap is
    # budget.tts_calls).
    gate_settings = emotion_gate_settings(config)
    literature = gate_settings["enabled"] and gate_settings["kind"] == "literature"
    # kind=literature: the gated axes read the neutral pool instead; only the rest still buy
    # per-sentence references, and the pool + control set is bought once per base.
    arousal_axes = axes - len(GATED_AXES) if literature else axes
    emotion_gate_tts = EMOTION_GATE_LINES * arousal_axes if gate_settings["enabled"] else 0
    reference_tts = reference_tts_estimate() if literature else 0
    # Acceptance evidence: 36 calls per axis (12 neutral-script + 6 emotional, both voices),
    # neutral excluded. Intonation stress: <= 12 lines per axis x reps.
    acceptance_tts = (
        ACCEPTANCE_CALLS_PER_AXIS * (axes - 1)
        if prop(loop, "acceptance_evidence") is not False
        else 0
    )
    stress_reps = coalesce(prop(loop, "auto_stress_reps"), 0)
    stress_tts = stress_reps * STRESS_LINES_PER_AXIS * axes
    finalize_line = (
        f"Stage 4 finalize    : 인수 증거 TTS ≤{js_str(acceptance_tts)} + "
        f"스트레스 TTS ≤{js_str(stress_tts)} (감정 합불은 사람 청취)"
        if acceptance_tts or stress_tts
        else "Stage 4 finalize    : 네트워크 호출 없음"
    )
    design = config["voice_design"]
    if uses_existing_base:
        design_lines = [
            f"Stage 2 design-base : 기존 base {js_str(base['reference_id'])}",
            f"                      + TTS {js_str(design_tts)}회 (centroid) + 클론 0회",
        ]
    else:
        design_lines = [
            f"Stage 2 design-base : voice-design {js_str(design['rounds_cap'])}회 이하 "
            f"(후보 n={js_str(design['n'])}, 요청당 ~2000크레딧)",
            f"                      + TTS {js_str(design_tts)}회 "
            f"(base 클립 {js_str(base['clip_count'])} + "
            f"centroid {js_str(base['centroid_line_count'])}) + 클론 1회",
        ]

    override_reference = prop(base_override, "reference_id")
    override_actor = prop(base_override, "voice_actor_name")
    reclone_retries = coalesce(prop(loop, "reclone_retries"), 0) or 0
    lines = ["=== dry-run: 호출 계획 (네트워크 호출 없음) ==="]
    if truthy(override_reference):
        actor = f" (성우 {js_str(override_actor)})" if truthy(override_actor) else ""
        lines.append(
            f"base 오버라이드     : {js_str(override_reference)} → "
            f"set {js_str(config['set_name'])}{actor}"
        )
    lines.append(
        f"Stage 1 calibration : 아티팩트 로드 ({js_str(prop(cal, 'artifact'))}) — TTS 0회"
        if truthy(prop(cal, "artifact"))
        else (
            f"Stage 1 calibration : TTS {js_str(cal_tts)}회 "
            f"({js_str(cal['voice_count'])}성우 × {axes}감정 × "
            f"{js_str(cal['lines_per_emotion'])}줄) + GET /model 검색"
        )
    )
    lines += design_lines
    gate_note = f" + 감정 게이트 중립본 ~{js_str(emotion_gate_tts)}회" if emotion_gate_tts else ""
    if reference_tts:
        gate_note += f" + 감정 게이트 기준(중립 풀·통제셋) ~{js_str(reference_tts)}회"
    lines.append(
        f"Stage 3 emotion-loop: TTS {js_str(loop_min)}~{js_str(loop_max)}회 + "
        f"게이트 TTS {js_str(gate_tts)}회{gate_note} + "
        f"클론 {axes}~{js_str(axes * (1 + reclone_retries))}회"
    )
    if uses_promotion:
        lines.append(
            f"                      + 승격 재앵커링 TTS {js_str(base['centroid_line_count'])}회 "
            "(neutral 클론을 base로 승격 후 centroid 재생성)"
        )
    lines += [
        finalize_line,
        "",
        "=== 예산 캡 ===",
        f"TTS 호출        : {js_str(config['budget']['tts_calls'])}",
        f"voice-design    : {js_str(config['budget']['voice_design_requests'])}",
        f"모델 생성       : {js_str(config['budget']['model_creates'])}",
        "",
    ]
    instruction = js_str(design["instruction"])
    if uses_existing_base:
        lines.append("voice_design.instruction: 기존 base 사용으로 적용되지 않음")
    elif instruction.strip():
        preview = u16_slice(instruction, 0, INSTRUCTION_PREVIEW)
        lines.append(f'voice_design.instruction: "{preview}..."')
    else:
        lines.append("경고: voice_design.instruction이 비어 있습니다 — Stage 2에서 중단됩니다.")
    return lines


def print_dry_run(
    config: Mapping[str, Any], base_override: Any = None, *, out: TextIO = sys.stdout
) -> None:
    print("\n".join(dry_run_lines(config, base_override)), file=out, flush=True)


def rebuild_dry_run_plan(
    config: Mapping[str, Any],
    state: Mapping[str, Any],
    run_id: str,
    axes: Sequence[str],
    mode: str,
) -> dict[str, Any]:
    """Per-axis next generation and the worst-case budget; ``reclone`` also reports feasibility."""

    loop = config["emotion_loop"]
    gate_neutral = EMOTION_GATE_LINES if truthy(prop(prop(loop, "emotion_gate"), "enabled")) else 0
    reclone_retries = coalesce(prop(loop, "reclone_retries"), 0) or 0
    plan = []
    for axis_id in axes:
        record = prop(prop(state, "emotions"), axis_id)
        if mode == "reclone":
            preview = prepare_reclone(copy.deepcopy(None if record is UNDEFINED else record))
            entry: dict[str, Any] = {"axis": axis_id, "mode": mode, "feasible": preview["ok"]}
            if preview["ok"]:
                entry["exclude_flat_clips"] = len(preview["excluded"])
                entry["clips_remaining"] = preview["remaining"]
            else:
                entry["reason"] = preview["reason"]
            entry["worst_case"] = {"tts": 4, "model_creates": 1 + reclone_retries}
            plan.append(entry)
            continue
        generation = coalesce(prop(record, "generation"), 1) + (1 if truthy(record) else 0)
        plan.append(
            {
                "axis": axis_id,
                "mode": mode,
                "next_generation": generation,
                "worst_case": {
                    "tts": loop["per_emotion_tts_cap"] + GATE_LINES_PER_AXIS + gate_neutral,
                    "model_creates": 1 + reclone_retries,
                },
            }
        )
    budget = prop(state, "budget")
    return {
        "tool": "run-pipeline --rebuild-axis",
        "decision": "",
        "run_id": run_id,
        "trigger": "human",
        "preserves": "이전 기록은 emotions_history, 이전 오디오는 기존 폴더 그대로",
        "plan": plan,
        "budget_remaining": {
            "tts_calls": config["budget"]["tts_calls"] - coalesce(prop(budget, "tts_calls"), 0),
            "model_creates": config["budget"]["model_creates"]
            - coalesce(prop(budget, "model_creates"), 0),
        },
    }


# -- run -------------------------------------------------------------------------------------


def _rebuild_axes(flags: Mapping[str, Any]) -> list[str]:
    raw = prop(flags, "rebuild_axis")
    if not truthy(raw):
        return []
    return [part.strip() for part in js_str(raw).split(",") if part.strip()]


def _base_override(flags: Mapping[str, Any]) -> dict[str, Any] | None:
    if not truthy(prop(flags, "base_reference_id")):
        return None
    override = {"reference_id": js_str(flags["base_reference_id"])}
    if truthy(prop(flags, "voice_actor_name")):
        override["voice_actor_name"] = js_str(flags["voice_actor_name"])
    return override


async def run_pipeline(  # noqa: PLR0912, PLR0915 - the JS main() in one place
    argv: Sequence[str],
    *,
    work: WorkRoot,
    deps: PipelineDeps | None = None,
    api_key: Any = None,
    out: TextIO | None = None,
    clock: Clock = utc_now_iso,
    resources_root: Path = VOICE_RESOURCES,
    default_set: str = DEFAULT_CONFIG_SET,
    make_run_id: Callable[[], str] = format_run_id,
) -> dict[str, Any] | None:
    """Drive one pipeline invocation. Returns the final state, or ``None`` for a dry run."""

    flags = parse_argv(argv)
    out = sys.stdout if out is None else out
    say = lambda message: print(message, file=out, flush=True)  # noqa: E731

    resume = js_str(flags["resume"]) if truthy(prop(flags, "resume")) else None
    resumed_state = work.load_state(resume) if resume else None
    set_name = resolve_config_set(
        flags, resumed_state, default=default_set, resources_root=resources_root
    )
    config = load_config(set_name, resources_root=resources_root)
    if resume and not truthy(prop(flags, "config")):
        say(f"설정: {state_config_path(set_name)} (런 state에서)")

    override_from_flags = _base_override(flags)
    if override_from_flags and resume:
        raise PipelineError(
            "--base-reference-id는 재개와 함께 쓸 수 없습니다 — "
            "오버라이드는 그 런의 state가 보존합니다."
        )
    if truthy(prop(flags, "voice_actor_name")) and not truthy(prop(flags, "base_reference_id")):
        raise PipelineError("--voice-actor-name은 --base-reference-id와 함께 씁니다.")
    language = _language_flag(flags)
    if language and resume:
        raise PipelineError(
            "--language는 재개와 함께 쓸 수 없습니다 — 대본 언어는 그 런의 state가 보존합니다."
        )

    rebuild_axes = _rebuild_axes(flags)
    rebuild_mode = js_str(coalesce(prop(flags, "rebuild_mode"), "recollect"))
    if rebuild_axes:
        for axis_id in rebuild_axes:
            if axis_id not in EMOTION_IDS:
                raise PipelineError(f"알 수 없는 축: {axis_id} ({', '.join(EMOTION_IDS)})")
        if rebuild_mode not in REBUILD_MODES:
            raise PipelineError(f"--rebuild-mode는 recollect|reclone 중 하나다: {rebuild_mode}")
        if not resume:
            raise PipelineError("재생성은 기존 런에서만 한다 — --resume=<run-id>와 함께")
        if truthy(prop(flags, "dry_run")):
            plan = rebuild_dry_run_plan(config, resumed_state, resume, rebuild_axes, rebuild_mode)
            say(json.dumps(plan, ensure_ascii=False, indent=2))
            return None

    if truthy(prop(flags, "dry_run")):
        with_override = apply_base_override(config, override_from_flags)
        print_dry_run(with_override, override_from_flags, out=out)
        return None

    if deps is None:
        raise PipelineError("파이프라인 의존성(Fish·ffmpeg·임베딩·원장)이 조립되지 않았습니다.")
    if not truthy(api_key):
        raise PipelineError(".env에 FISH_AUDIO_API_KEY가 필요합니다.")

    if resume:
        state = resumed_state
        assert state is not None
        select_given = prop(flags, "select_candidate") is not UNDEFINED
        if state["status"] == "awaiting_user" and (
            select_given or truthy(prop(flags, "auto_select"))
        ):
            state["status"] = "running"
            state["note"] = None
        elif state["status"] in ("failed", "needs_attention"):
            # failed and needs_attention runs may be resumed too.
            state["status"] = "running"
            state["note"] = None
        # Clip review decisions dropped by the worker (or a human) release the pause.
        if truthy(prop(flags, "clip_decisions")):
            payload = json.loads(Path(js_str(flags["clip_decisions"])).read_text(encoding="utf-8"))
            decisions = payload.get("decisions") if isinstance(payload, dict) else None
            applied = apply_clip_decisions(
                state,
                decisions if decisions is not None else payload,
                per_emotion_cap=config["emotion_loop"]["per_emotion_tts_cap"],
                clock=clock,
            )
            say(f"클립 결정 적용: {', '.join(applied['applied'])}")
            for warning in applied["warnings"]:
                say(f"⚠ {warning}")
            state["status"] = "running"
            state["note"] = None
            work.save_state(state, now=clock())
        # Archive the existing axis records; emotion-loop then starts a new generation or clone.
        if rebuild_axes:
            for axis_id in rebuild_axes:
                if rebuild_mode == "reclone":
                    result = prepare_reclone(state["emotions"][axis_id])
                    if not result["ok"]:
                        raise PipelineError(f"[{axis_id}] 재클론 불가: {result['reason']}")
                    say(
                        f"[{axis_id}] 재클론 준비 — flat 클립 {len(result['excluded'])}개 제외, "
                        f"재료 {result['remaining']}개로 다시 굽는다"
                    )
                else:
                    generation = archive_emotion_record(
                        state, axis_id, "사람 재생성 지시 (--rebuild-axis)", clock=clock
                    )["generation"]
                    say(
                        f"[{axis_id}] {js_str(generation)}세대 재수집 — "
                        "이전 기록은 emotions_history에, 이전 오디오는 제자리에 보존"
                    )
            state["stage"] = "emotion-loop"
            state["status"] = "running"
            state["note"] = None
            work.save_state(state, now=clock())
    else:
        run_id = js_str(flags["run_id"]) if truthy(prop(flags, "run_id")) else make_run_id()
        state = create_state(run_id, state_config_path(set_name), clock=clock)
        # The run's script language (voices.language via the worker). Old states have none: ko.
        state["language"] = language or DEFAULT_SCRIPT_LANGUAGE
        if override_from_flags:
            state["base_override"] = override_from_flags
        # Reuse another run's calibration and skip straight to design-base.
        seed_from = prop(flags, "seed_calibration_from")
        if truthy(seed_from):
            source = work.load_state(js_str(seed_from))
            if prop(prop(source, "calibration"), "t_op") is UNDEFINED:
                raise PipelineError(f"런 {js_str(seed_from)}에 재사용할 보정 결과가 없습니다.")
            # The threshold is speaker-independent but the catalogue is not: a run calibrated
            # on Japanese popular voices seeds only runs that would calibrate on Japanese.
            wanted = calibration_language(config, state["language"])
            source_language = prop(source["calibration"], "language")
            source_language = js_str(source_language) if truthy(source_language) else "ja"
            if source_language != wanted:
                raise PipelineError(
                    f"런 {js_str(seed_from)}의 보정은 {source_language} 인기 성우 기준인데 이 런"
                    f"(Voice 언어 {state['language']})은 {wanted} 기준이 필요합니다."
                )
            state["calibration"] = copy.deepcopy(source["calibration"])
            state["stage"] = "design-base"
            say(
                f"보정 재사용: {js_str(seed_from)} "
                f"(T_op={to_fixed(state['calibration']['t_op'], 4)})"
            )
        work.save_state(state, now=clock())
        say(f"새 런: {state['run_id']}")

    # New runs and resumes alike apply state.base_override to a copy of the config.
    if truthy(prop(state, "base_override")):
        config = apply_base_override(config, state["base_override"])
        say(
            f"base 오버라이드 적용: {state['base_override']['reference_id']} → "
            f"set {config['set_name']}"
        )

    ctx = RunContext(
        config=config,
        state=state,
        work=work,
        deps=deps,
        select_candidate=prop(flags, "select_candidate"),
        auto_select=truthy(prop(flags, "auto_select")),
        out=out,
        clock=clock,
        resources_root=resources_root,
    )

    if truthy(prop(flags, "stage")):
        name = js_str(flags["stage"])
        if name not in STAGES:
            raise PipelineError(f"알 수 없는 스테이지: {name} ({', '.join(STAGES)})")
        await STAGE_RUNNERS[name](ctx)
    else:
        while state["status"] == "running" and state["stage"] != "done":
            await STAGE_RUNNERS[state["stage"]](ctx)
            if state["status"] == "awaiting_user":
                say("\n사용자 입력 대기 상태로 저장했습니다. 위 안내대로 --resume 하세요.")
                return state

    if state["stage"] == "done":
        say(f"\n파이프라인 완료 (run {state['run_id']}).")
        say(
            f"예산 사용: TTS {js_str(state['budget']['tts_calls'])}, "
            f"voice-design {js_str(state['budget']['voice_design_requests'])}, "
            f"클론 {js_str(state['budget']['model_creates'])}"
        )
    elif state["status"] == "needs_attention":
        say(f"\n⚠ 일부 축이 접혀 멈췄습니다 (run {state['run_id']}).")
        say(f"   {state['note']}")
    return state


# -- assembly --------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def pipeline_deps(settings: Any, *, voice_id: Any = None):
    """Real ports: one httpx client, the ffmpeg binaries, lazy ML and the ledger registry."""

    import httpx  # noqa: PLC0415 - only the real run needs it

    from app.db.emotion_scripts_repository import EmotionScriptsRepository  # noqa: PLC0415
    from app.db.session import Database  # noqa: PLC0415
    from app.db.voice_ledger_repository import VoiceLedgerRepository  # noqa: PLC0415
    from app.generation.ports import (  # noqa: PLC0415
        EmotionFeatureGateway,
        FishGateway,
        ProsodyGateway,
        QualityGateway,
        SpeakerGateway,
    )
    from app.generation.registry_store import (  # noqa: PLC0415
        DbScriptSource,
        LedgerRegistryStore,
        MissingRegistry,
        MissingScripts,
    )
    from app.media.ffmpeg import build_ffmpeg_client  # noqa: PLC0415

    database = None
    database_url = settings.database_url_value
    if database_url:
        database = Database.from_url(database_url, pool_size=settings.database_pool_size)
        registry: Any = LedgerRegistryStore(
            VoiceLedgerRepository(database, database), voice_id=voice_id
        )
        scripts: Any = DbScriptSource(EmotionScriptsRepository(database))
    else:
        registry = MissingRegistry()
        scripts = MissingScripts()
    async with httpx.AsyncClient() as client:
        try:
            yield PipelineDeps(
                fish=FishGateway(api_key=settings.fish_audio_api_key_value, client=client),
                ffmpeg=build_ffmpeg_client(settings),
                speaker=SpeakerGateway(cache_dir=settings.ml_cache_dir),
                prosody=ProsodyGateway(),
                registry=registry,
                scripts=scripts,
                emotion_features=EmotionFeatureGateway(),
                quality=QualityGateway(cache_dir=settings.ml_cache_dir),
            )
        finally:
            if database is not None:
                await database.dispose()

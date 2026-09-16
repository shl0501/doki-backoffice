# ruff: noqa: E501  (the usage text is laid out for the terminal)
"""``ab-batch`` — the blind A/B evaluation batch.

Port of ``voice-lab/evaluation/run-ab-batch.mjs`` plus ``evaluation/ab/{cli,run,tts}.mjs``.
Same shape as the JS: classify once, then synthesize every line twice (baseline = neutral voice
with the plain text, routed = the classified emotion voice with the cue-annotated text), record
each call, concatenate per repetition and seal the blind answer key.

Deliberate differences from the JS, all forced by the move into this backend:

1. **``--voice-id=<uuid>`` replaces ``--set``** (plan item (b)). Profiles come from the
   backoffice ledger's published snapshot (:mod:`app.evaluation.voice_snapshot`), not from the
   product API's ``GET /voices`` ``sets[]``, which no longer exists. ``--set``/``--profiles``
   are refused with a pointer to ``--voice-id``.
2. **``--classification-file`` works.** The JS called ``validateProvidedClassification`` with
   three arguments, so the cue allowlist was always ``undefined`` and every run died with
   "허용 cue 어휘가 필요합니다". The allowlist is now fetched (``GET /voices``, falling back to
   ``GET /voice-capabilities``) and passed in.
3. **``--dry-run`` makes no network call at all.** The JS "dry-run" still called ``GET /voices``
   and ``GET /tts/recipe`` on the product API; this one prints the call plan from local input
   only, so it runs with no keys, no database and no server. (That is also why no golden exists
   for it — the JS plan could not be captured without a live 8787.)
4. **Recording is direct.** ``run_recorder`` writes through the repositories instead of the
   twelve runner-only HTTP routes. ``writeEvaluationCsv``/``writeSummary`` were no-ops and are
   not ported: scores are collected by the Blind screen (``POST /runs/:id/evaluation``).
5. **The Fish model** defaults to the recipe's ``model`` instead of the product's global
   ``GET /voices`` ``model`` field, which moved to ``GET /voice-capabilities``.

Unchanged: the recipe is mandatory for any Fish call (no invented defaults), ``temperature`` and
``top_p`` fall back to ``recipe.evaluation_defaults``, a classification failure means zero
generations, and the first failed line stops the batch with no concatenation.
"""

import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from app.clients.fish import create_ab_tts_caller
from app.domain.voice._js import UNDEFINED, Clock, coalesce, prop, truthy, utc_now_iso
from app.domain.voice.ab_cli import number_option, parse_router_cli
from app.domain.voice.blind_ab import build_generation_jobs, choose_blind_mappings
from app.domain.voice.classification import (
    split_script_into_lines,
    validate_provided_classification,
)
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.run_record import split_call_record
from app.domain.voice.runtime_utils import format_run_id, serialize_error
from app.domain.voice.script_generation import DEFAULT_SCRIPT_BRIEF, SCRIPT_EMOTION_TARGETS
from app.evaluation.voice_snapshot import load_voice_profile_snapshot
from app.resources import VOICE_ASSET_DIR
from app.services.run_recorder import RunRecorder

BOOLEAN_FLAGS = ["help", "dry-run", "classify-only", "generate-script"]
VALUE_FLAGS = [
    "voice-id", "server", "text", "text-file", "repeat", "temperature", "top-p", "output-dir",
    "script-brief", "classification-file", "model", "classifier-model", "service-tier",
]  # fmt: skip
_VOICE_ID_HINT = " (평가 대상은 이제 --voice-id=<uuid>로 고른다)"
HINTS = {
    "set": _VOICE_ID_HINT,
    "voice-set": _VOICE_ID_HINT,
    "profiles": _VOICE_ID_HINT,
    "config": " (Fish 기본값은 레시피가 든다)",
}

DEFAULT_TEXT_FILE = VOICE_ASSET_DIR / "emotion-coverage-script.txt"
VOICE_ID_REQUIRED = "--voice-id=<uuid>가 필요합니다 (원장의 발행된 Voice)."
NO_RECIPE = (
    "제품 API가 TTS 레시피를 주지 않습니다(GET /api/v1/tts/recipe). "
    "레시피 없이 Fish 요청 기본값을 지어내지 않습니다."
)
NO_CUE_VOCABULARY = (
    "--classification-file에는 허용 cue 어휘가 필요합니다 — 제품 API의 GET /voices 또는 "
    "GET /voice-capabilities가 cue 목록을 주지 않았습니다."
)
NO_OPENAI_KEY = "--generate-script에는 이 프로세스의 OPENAI_API_KEY가 필요합니다."
_CUE_KEYS = ("cue_vocabulary", "cue_allowlist", "cues", "cue_descriptions")


def usage_text() -> str:
    return """A/B batch (baseline vs routed) — blind evaluation run

Usage:
  voice-backoffice ab-batch --voice-id=<uuid> [options]

Options:
  --voice-id <uuid>       Voice in the backoffice ledger (its published version supplies the profiles)
  --server <url>          Product API base URL (default: VOICE_SVC_BASE / EMOTION_VOICE_SERVER)
  --text <text>           Script text
  --text-file <path>      UTF-8 script file (default: resources/voice/assets/emotion-coverage-script.txt)
  --repeat <1..10>        A/B repetitions (default: 1)
  --temperature <0..1>    Fish sampling temperature (default: recipe evaluation_defaults)
  --top-p <0..1>          Fish nucleus sampling value, 0 excluded (default: recipe evaluation_defaults)
  --output-dir <path>     Exact scratch directory (default: <work root>/results/<timestamp>)
  --generate-script       Generate a new 16-line script before classification
  --script-brief <text>   Scenario guidance for script generation
  --classification-file <path>
                          Use a reviewed classification JSON instead of calling the classifier
  --classify-only         Classify and record, without any Fish TTS call
  --model <id>            Fish TTS model (default: the recipe's model)
  --classifier-model <id> Classifier model for the product API
  --service-tier <tier>   OpenAI processing queue: default | fast
  --dry-run               Print the call plan — no network, no database, no files
  --help                  Show this help

TTS calls Fish from this process; the request recipe comes from GET /tts/recipe on the product API.
  FISH_AUDIO_API_KEY       Fish billing lands on this key
  OPENAI_API_KEY           needed here for --generate-script only
  DATABASE_URL, S3_BUCKET  the run record (runs, calls, audio, outputs, answer key)
"""


@dataclass
class AbBatchDeps:
    """Everything the batch reaches outside its own process (tests pass fakes)."""

    runs: Any = None
    ledger: Any = None
    voice_svc: Any = None
    media: Any = None
    openai: Any = None
    fish_api_key: Any = None
    work_root: Path = field(default_factory=lambda: Path.cwd() / ".voice-work")
    request_audio_impl: Any = None
    # Injected so a test does not wait out the one-second Fish retry pause.
    sleep: Any = None
    clock: Clock = utc_now_iso
    random: Callable[[], Any] | None = None
    secrets: Sequence[Any] = ()
    out: TextIO = field(default_factory=lambda: sys.stdout)

    def say(self, message: Any) -> None:
        print(message, file=self.out, flush=True)


# ---------------------------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------------------------


def parse_ab_batch_argv(argv: Sequence[str]) -> dict[str, Any]:
    return parse_router_cli(
        argv, boolean_flags=BOOLEAN_FLAGS, value_flags=VALUE_FLAGS, hints=HINTS
    )


def load_text(args: Mapping[str, Any]) -> str:
    if args.get("text") and args.get("text-file"):
        raise VoiceDomainError("--text와 --text-file은 함께 사용할 수 없습니다.")
    if args.get("text"):
        return str(args["text"])
    path = Path(str(args["text-file"])).resolve() if args.get("text-file") else DEFAULT_TEXT_FILE
    value = path.read_text(encoding="utf-8")
    if not value.strip():
        raise VoiceDomainError(f"대본 파일이 비어 있습니다: {path}")
    return value


def assert_flag_combination(args: Mapping[str, Any]) -> None:
    if args.get("generate-script") and (args.get("text") or args.get("text-file")):
        raise VoiceDomainError("--generate-script는 --text 또는 --text-file과 함께 사용할 수 없습니다.")
    if args.get("generate-script") and args.get("classification-file"):
        raise VoiceDomainError("--generate-script는 --classification-file과 함께 사용할 수 없습니다.")


def create_run_directory(args: Mapping[str, Any], work_root: Path) -> Path:
    """``--output-dir`` exactly, else ``<work root>/results/<timestamp>`` with a numeric suffix."""

    if args.get("output-dir"):
        candidate = Path(str(args["output-dir"])).resolve()
        if candidate.exists():
            raise VoiceDomainError(f"--output-dir가 이미 존재합니다: {candidate}")
        candidate.mkdir(parents=True)
        return candidate
    root = work_root / "results"
    root.mkdir(parents=True, exist_ok=True)
    base = format_run_id()
    suffix = 0
    while True:
        name = base if suffix == 0 else f"{base}-{suffix + 1:02d}"
        candidate = root / name
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            suffix += 1


def cue_allowlist_from(payload: Any) -> list[str] | None:
    """The cue vocabulary out of a ``GET /voices`` or ``GET /voice-capabilities`` body."""

    if not isinstance(payload, Mapping):
        return None
    for key in _CUE_KEYS:
        value = payload.get(key)
        if isinstance(value, Mapping):
            value = list(value.keys())
        if not isinstance(value, list) or not value:
            continue
        cues = []
        for entry in value:
            if isinstance(entry, str):
                cues.append(entry)
            elif isinstance(entry, Mapping):
                name = coalesce(
                    prop(entry, "cue"), coalesce(prop(entry, "tag"), prop(entry, "id"))
                )
                if isinstance(name, str):
                    cues.append(name)
        if cues:
            return cues
    return None


async def fetch_cue_allowlist(voice_svc: Any) -> list[str]:
    """``GET /voices`` as the JS did, then ``GET /voice-capabilities`` (where it lives now)."""

    for call in (voice_svc.voices, voice_svc.voice_capabilities):
        try:
            cues = cue_allowlist_from(await call())
        except Exception:  # noqa: BLE001 - either face may be absent; the next one decides
            continue
        if cues:
            return cues
    raise VoiceDomainError(NO_CUE_VOCABULARY)


def _get(item: Any, key: str, fallback: Any = None) -> Any:
    value = prop(item, key)
    return fallback if value is UNDEFINED else value


def normalize_classified_lines(
    items: Any, lines: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Product ``POST /classify`` rows -> run-record lines.

    The product API returns a per-line ``emotion``; the ledger profile ids *are* the emotion
    names, so ``selected_profile_id`` falls back to it (``build_generation_jobs`` still checks
    the id against the published profiles).
    """

    if not isinstance(items, list) or len(items) != len(lines):
        count = len(items) if isinstance(items, list) else 0
        raise VoiceDomainError(f"분류 결과의 줄 수가 다릅니다: {count} vs {len(lines)}")
    by_index: dict[Any, Any] = {}
    for position, item in enumerate(items):
        by_index[_get(item, "index", position)] = item
    out = []
    for line in lines:
        item = by_index.get(line["index"])
        if item is None:
            raise VoiceDomainError(f"줄 {line['index']}의 분류 결과가 없습니다.")
        out.append(
            {
                "index": line["index"],
                "text": line["text"],
                "annotated_text": _get(item, "annotated_text", line["text"]),
                "selected_profile_id": _get(
                    item, "selected_profile_id", _get(item, "emotion")
                ),
                "primary_emotion": _get(item, "primary_emotion"),
                "intensity": _get(item, "intensity"),
                "cues": _get(item, "cues", []),
                "reason": _get(item, "reason", ""),
            }
        )
    return out


# ---------------------------------------------------------------------------------------------
# dry run
# ---------------------------------------------------------------------------------------------


def dry_run_plan(args: Mapping[str, Any]) -> dict[str, Any]:
    """The call plan, from local input only. No client is touched."""

    assert_flag_combination(args)
    generate_script = args.get("generate-script") is True
    lines = None if generate_script else split_script_into_lines(load_text(args))
    repetitions = number_option(args, "repeat", 1, 1, 10, integer=True)
    temperature = number_option(args, "temperature", None, 0, 1)
    top_p = number_option(args, "top-p", None, 0, 1, exclusive_min=True)
    expected = len(SCRIPT_EMOTION_TARGETS) if generate_script else len(lines or [])
    classification_file = (
        str(Path(str(args["classification-file"])).resolve())
        if args.get("classification-file")
        else None
    )
    return {
        "voice_id": args.get("voice-id") or None,
        "server": args.get("server") or None,
        "recipe": "fetched at run time (GET /tts/recipe)",
        "generate_script": generate_script,
        "script_brief": (args.get("script-brief") or DEFAULT_SCRIPT_BRIEF)
        if generate_script
        else None,
        "lines": lines,
        "expected_line_count": expected,
        "repetitions": repetitions,
        "temperature": temperature,
        "top_p": top_p,
        "classifier_model": args.get("classifier-model") or None,
        "service_tier": args.get("service-tier") or None,
        "classification_file": classification_file,
        "planned_script_generation_calls": 1 if generate_script else 0,
        "planned_classifier_calls": 0 if classification_file else 1,
        "planned_fish_calls": 0
        if args.get("classify-only")
        else expected * int(repetitions) * 2,
    }


# ---------------------------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------------------------


async def run_ab_batch(argv: Sequence[str], *, deps: AbBatchDeps) -> dict[str, Any]:
    """Execute one batch and return ``{run_id, status, failures}``."""

    args = parse_ab_batch_argv(argv)
    assert_flag_combination(args)
    voice_id = args.get("voice-id")
    if not voice_id:
        raise VoiceDomainError(VOICE_ID_REQUIRED)

    classification_path = (
        Path(str(args["classification-file"])).resolve()
        if args.get("classification-file")
        else None
    )
    generate_script = args.get("generate-script") is True
    classify_only = args.get("classify-only") is True
    repetitions = int(number_option(args, "repeat", 1, 1, 10, integer=True))

    voices = await load_voice_profile_snapshot(deps.ledger, voice_id, clock=deps.clock)
    recipe = await deps.voice_svc.recipe()
    if not truthy(recipe):
        raise VoiceDomainError(NO_RECIPE)
    defaults = prop(recipe, "evaluation_defaults")
    temperature = number_option(
        args, "temperature", coalesce(prop(defaults, "temperature"), None), 0, 1
    )
    top_p = number_option(
        args, "top-p", coalesce(prop(defaults, "top_p"), None), 0, 1, exclusive_min=True
    )

    lines = None if generate_script else split_script_into_lines(load_text(args))
    expected_line_count = len(SCRIPT_EMOTION_TARGETS) if generate_script else len(lines or [])
    planned_fish_calls = expected_line_count * repetitions * 2
    script_brief = args.get("script-brief") or DEFAULT_SCRIPT_BRIEF

    run_dir = create_run_directory(args, deps.work_root)
    run_id = run_dir.name
    recorder = RunRecorder(
        deps.runs,
        run_id=run_id,
        run_dir=run_dir,
        character_id=voices.character_id,
        voice_snapshot=voices.snapshot,
        clock=deps.clock,
    )
    deps.say(f"Storage: backoffice Postgres + S3 (run {run_id})")

    generation = None
    if generate_script:
        if deps.openai is None:
            raise VoiceDomainError(NO_OPENAI_KEY)
        from app.clients.openai_client import request_script_generation  # noqa: PLC0415

        model_name = args.get("classifier-model")
        deps.say(f"Generating {len(SCRIPT_EMOTION_TARGETS)}-line script ...")
        generation = await request_script_generation(
            client=deps.openai, model=model_name, brief=script_brief
        )
        lines = [{"index": row["index"], "text": row["text"]} for row in generation["lines"]]
        recorder.record_generation(generation, lines)
        deps.say(f"Generated script: {generation['title']}")

    classification = await _classify(
        deps,
        args,
        voice_id=voice_id,
        lines=lines or [],
        profiles=voices.profiles,
        classification_path=classification_path,
    )
    recorder.record_classification(classification)

    mappings = choose_blind_mappings(repetitions, deps.random)
    report: dict[str, Any] = {
        "version": 2,
        "started_at": deps.clock(),
        "status": "classified_only" if classify_only else "running",
        "profile_file": None,
        "voice_set": voices.character_id,
        "voice_id": str(voice_id),
        "server": getattr(deps.voice_svc, "base", None),
        "model": args.get("model") or coalesce(prop(recipe, "model"), None),
        "temperature": temperature,
        "top_p": top_p,
        "repetitions": repetitions,
        "generated_script": generate_script,
        "script_brief": script_brief if generate_script else None,
        "planned_fish_calls": planned_fish_calls,
        "baseline_profile_id": voices.baseline_profile_id,
        "lines": classification["lines"],
        "generator": None
        if generation is None
        else {
            "endpoint": generation.get("endpoint"),
            "model": generation.get("model"),
            "usage": generation.get("usage"),
            "title": generation.get("title"),
            "summary": generation.get("summary"),
        },
        "classifier": {
            "endpoint": classification["endpoint"],
            "model": classification["model"],
            "usage": classification["usage"],
            "source_file": classification["source_file"] or None,
        },
        "results": [],
        "combined_outputs": [],
    }
    await recorder.save_manifest(report)

    if classify_only:
        deps.say(f"\nClassification result: run {run_id}")
        deps.say(f"Model: {classification['model']}")
        deps.say(f"Lines: {len(classification['lines'])}")
        return {"run_id": run_id, "status": report["status"], "failures": 0}

    tts = create_ab_tts_caller(
        recipe=recipe,
        voice_set=voices.as_voice_set(),
        model=args.get("model"),
        api_key=deps.fish_api_key,
        request_audio_impl=deps.request_audio_impl,
        sleep=deps.sleep,
        probe=getattr(deps.media, "probe_audio", None),
    )
    deps.say(f"TTS recipe: {tts.recipe_version or '(no version)'}")

    stopped = False
    for repetition in range(1, repetitions + 1):
        repeat_id = f"{repetition:02d}"
        jobs = build_generation_jobs(
            classification["lines"],
            voices.profile_ids,
            voices.baseline_profile_id,
            mappings[repetition - 1],
        )
        for job in jobs:
            line_id = f"{job['line_index'] + 1:03d}"
            output_path = recorder.segment_target(job["letter"], repeat_id, line_id)["path"]
            prepared = tts.prepare(
                profile_id=job["profile_id"],
                text=job.get("text", UNDEFINED),
                temperature=temperature,
                top_p=top_p,
            )
            deps.say(f"[{repeat_id}] {job['letter']} line {line_id} / {job['profile_id']} ...")
            try:
                outcome: dict[str, Any] = await tts.send(
                    payload=prepared["payload"],
                    record=prepared["record"],
                    output_path=output_path,
                )
            except Exception as error:  # noqa: BLE001 - a failed call is recorded, not raised
                outcome = {
                    "status": "failed",
                    "output": output_path,
                    "request": prepared["record"],
                    "error": serialize_error(error, deps.secrets),
                }
                stopped = True
            split = split_call_record(repetition, job, outcome)
            report["results"].append(split["entry"])
            recorder.append_call_evidence(split["evidence"])
            await recorder.save_manifest(report)
            if stopped:
                break
        if stopped:
            break

    failures = [item for item in report["results"] if item.get("status") != "passed"]
    if not failures:
        await _concatenate(deps, recorder, report, run_dir, repetitions)
        report["status"] = "passed"
    else:
        report["status"] = "failed"

    await recorder.seal_blind(mappings)
    await recorder.save_manifest(report)
    if not failures:
        recorder.cleanup_local()

    deps.say(json.dumps({"run_id": run_id, "storage": recorder.engine, "status": report["status"]}, ensure_ascii=False))
    deps.say(f"\nResult: run {run_id}")
    deps.say(f"Status: {report['status']}")
    if failures:
        deps.say(f"{len(failures)} TTS request(s) failed; combined A/B files were not created.")
    return {"run_id": run_id, "status": report["status"], "failures": len(failures)}


async def _classify(
    deps: AbBatchDeps,
    args: Mapping[str, Any],
    *,
    voice_id: Any,
    lines: Sequence[Mapping[str, Any]],
    profiles: Sequence[Mapping[str, Any]],
    classification_path: Path | None,
) -> dict[str, Any]:
    if classification_path is not None:
        deps.say(f"Using provided classification for {len(lines)} lines ...")
        allowed_cues = await fetch_cue_allowlist(deps.voice_svc)
        payload = json.loads(classification_path.read_text(encoding="utf-8"))
        return {
            "endpoint": None,
            "response_id": None,
            "model": "provided-classification",
            "usage": None,
            "source_file": str(classification_path),
            # The arity bug is fixed here: the allowlist is the fourth argument.
            "lines": validate_provided_classification(payload, lines, profiles, allowed_cues),
        }
    deps.say(f"Classifying {len(lines)} lines via {getattr(deps.voice_svc, 'base', '')} ...")
    body: dict[str, Any] = {
        "voice_id": str(voice_id),
        "text": "\n".join(str(line["text"]) for line in lines),
    }
    if args.get("classifier-model"):
        body["classifier_model"] = args["classifier-model"]
    if args.get("service-tier"):
        body["service_tier"] = args["service-tier"]
    result = await deps.voice_svc.classify(body)
    return {
        "endpoint": getattr(deps.voice_svc, "classify_endpoint", None),
        "response_id": None,
        "model": _get(result, "model"),
        "usage": _get(result, "usage"),
        "source_file": None,
        "lines": normalize_classified_lines(_get(result, "lines"), lines),
    }


async def _concatenate(
    deps: AbBatchDeps,
    recorder: RunRecorder,
    report: dict[str, Any],
    run_dir: Path,
    repetitions: int,
) -> None:
    for repetition in range(1, repetitions + 1):
        repeat_id = f"{repetition:02d}"
        for letter in ("A", "B"):
            paths = [
                item["output"]
                for item in sorted(
                    (
                        entry
                        for entry in report["results"]
                        if entry["repetition"] == repetition and entry["letter"] == letter
                    ),
                    key=lambda entry: entry["line_index"],
                )
            ]
            combined = run_dir / f"{letter}-{repeat_id}.mp3"
            await deps.media.concat_segments(paths, str(combined))
            saved = await recorder.save_combined(letter, repeat_id, combined)
            report["combined_outputs"].append(
                {"repetition": repetition, "letter": letter, "output": saved["output"]}
            )

"""``voice-backoffice`` entry points for the seven evaluation and operational commands.

Each function takes the raw argv after the command name (the JS ``--flag=value`` style is kept,
so argparse never sees it), assembles what that command needs and returns a process exit code.
Failures print the message the JS printed — no traceback, secrets redacted.
"""

import asyncio
import json
import sys
from collections.abc import Sequence
from typing import Any

from app.config import Settings, get_settings
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.runtime_utils import parse_flags, serialize_error

EXIT_FAILED = 1
EXIT_STRESS_FAILED = 2
DEFAULT_STRESS_REPS = 10

RUN_ID_REQUIRED = "--run-id=<run id>가 필요합니다."
RUNS_REQUIRED = "--runs=<run id>[,<run id>…]가 필요합니다."
VOICE_ID_REQUIRED = "--voice-id=<uuid>가 필요합니다."


def _flag(flags: dict[str, Any], name: str) -> Any:
    value = flags.get(name)
    return None if value in (None, True, "") else value


def _report(error: BaseException, settings: Settings | None) -> int:
    secrets = settings.secret_values() if settings is not None else ()
    print(serialize_error(error, secrets)["message"], file=sys.stderr)
    return EXIT_FAILED


def _run(work: Any, settings: Settings | None = None) -> int:
    try:
        return asyncio.run(work)
    except Exception as error:  # noqa: BLE001 - the CLI reports the message, not a traceback
        return _report(error, settings)


# ---------------------------------------------------------------------------------------------


def ab_batch(raw_args: Sequence[str]) -> int:
    from app.evaluation.ab_batch import dry_run_plan, parse_ab_batch_argv, run_ab_batch, usage_text
    from app.evaluation.components import evaluation_resources, openai_client

    if any(arg in ("--help", "-h") for arg in raw_args):
        print(usage_text())
        return 0
    try:
        args = parse_ab_batch_argv(raw_args)
        if args.get("dry-run"):
            print(json.dumps(dry_run_plan(args), ensure_ascii=False, indent=2))
            return 0
        if not args.get("voice-id"):
            raise VoiceDomainError(VOICE_ID_REQUIRED)
    except Exception as error:  # noqa: BLE001
        return _report(error, None)

    settings = get_settings()

    async def go() -> int:
        async with evaluation_resources(
            settings, voice_id=args.get("voice-id"), base=args.get("server")
        ) as resources:
            deps = resources.ab_deps(openai=openai_client(settings))
            outcome = await run_ab_batch(raw_args, deps=deps)
            return EXIT_FAILED if outcome["failures"] else 0

    return _run(go(), settings)


def battery(raw_args: Sequence[str]) -> int:
    from app.evaluation.battery import BatteryDeps, run_battery, select_briefs
    from app.evaluation.components import evaluation_resources, openai_client

    flags = parse_flags(raw_args)
    voice_id = _flag(flags, "voice_id")
    if not voice_id:
        print(VOICE_ID_REQUIRED, file=sys.stderr)
        return EXIT_FAILED
    settings = get_settings()

    async def go() -> int:
        async with evaluation_resources(
            settings, voice_id=voice_id, base=_flag(flags, "server")
        ) as resources:
            deps = BatteryDeps(
                ab=resources.ab_deps(openai=openai_client(settings)),
                scoring=resources.scoring_deps(),
                ledger=resources.storage.voice_ledger,
                registry=resources.registry,
                work_root=resources.work_root,
                out=resources.out,
            )
            await run_battery(
                voice_id=voice_id,
                briefs=select_briefs(_flag(flags, "briefs")),
                deps=deps,
                label=_flag(flags, "label"),
                speaker_profile=_flag(flags, "profile"),
                speaker_profile_run=_flag(flags, "profile_run"),
            )
            return 0

    return _run(go(), settings)


def score_speaker(raw_args: Sequence[str]) -> int:
    from app.evaluation.components import evaluation_resources
    from app.evaluation.scoring import score_speaker as run_score

    flags = parse_flags(raw_args)
    run_id = _flag(flags, "run_id")
    if not run_id:
        print(RUN_ID_REQUIRED, file=sys.stderr)
        return EXIT_FAILED
    settings = get_settings()

    async def go() -> int:
        async with evaluation_resources(settings) as resources:
            await run_score(
                str(run_id),
                deps=resources.scoring_deps(),
                profile=_flag(flags, "profile"),
                profile_run=_flag(flags, "profile_run"),
            )
            return 0

    return _run(go(), settings)


def score_prosody(raw_args: Sequence[str]) -> int:
    from app.evaluation.components import evaluation_resources
    from app.evaluation.scoring import score_prosody as run_score

    flags = parse_flags(raw_args)
    runs = _flag(flags, "runs")
    if not runs:
        print(RUNS_REQUIRED, file=sys.stderr)
        return EXIT_FAILED
    settings = get_settings()

    async def go() -> int:
        async with evaluation_resources(settings) as resources:
            await run_score(
                str(runs).split(","), deps=resources.scoring_deps(), out_dir=_flag(flags, "out")
            )
            return 0

    return _run(go(), settings)


def _config_of(flags: dict[str, Any]) -> Any:
    from app.generation.pipeline import load_config  # noqa: PLC0415
    from app.resources import DEFAULT_CONFIG_SET, config_set_of  # noqa: PLC0415

    raw = _flag(flags, "config")
    name = (config_set_of(str(raw)) or str(raw)) if raw else DEFAULT_CONFIG_SET
    return load_config(name)


def accept_model(raw_args: Sequence[str]) -> int:
    from app.evaluation.acceptance import accept_model as run_accept
    from app.evaluation.components import evidence_resources

    flags = parse_flags(raw_args)
    settings = get_settings()

    async def go() -> int:
        config = _config_of(flags)
        voice_id = _flag(flags, "voice_id")
        async with evidence_resources(settings, config=config, voice_id=voice_id) as deps:
            await run_accept(
                deps=deps,
                emotion=flags.get("emotion"),
                version=_flag(flags, "version"),
                dry_run=bool(flags.get("dry_run")),
                update_registry=bool(flags.get("update_registry")),
                voice_id=voice_id,
            )
            return 0

    return _run(go(), settings)


def stress_test(raw_args: Sequence[str]) -> int:
    from app.evaluation.acceptance import stress_test as run_stress
    from app.evaluation.components import evidence_resources

    flags = parse_flags(raw_args)
    settings = get_settings()

    async def go() -> int:
        config = _config_of(flags)
        async with evidence_resources(
            settings, config=config, voice_id=_flag(flags, "voice_id")
        ) as deps:
            results = await run_stress(
                deps=deps,
                emotion=flags.get("emotion"),
                version=_flag(flags, "version"),
                reps=int(_flag(flags, "reps") or DEFAULT_STRESS_REPS),
            )
            return EXIT_STRESS_FAILED if any(not r["passed"] for r in results) else 0

    return _run(go(), settings)


def prune_registry(raw_args: Sequence[str]) -> int:
    from app.domain.voice.registry import voice_actor_name_for  # noqa: PLC0415
    from app.evaluation.components import ledger_resources
    from app.evaluation.prune import PruneDeps
    from app.evaluation.prune import prune_registry as run_prune

    flags = parse_flags(raw_args)
    settings = get_settings()

    async def go() -> int:
        config = _config_of(flags)
        voice_id = _flag(flags, "voice_id")
        async with ledger_resources(settings, voice_id=voice_id) as (_ledger, registry):
            await run_prune(
                deps=PruneDeps(
                    registry=registry,
                    config=config,
                    label=str(voice_id) if voice_id else voice_actor_name_for(config),
                    out=sys.stdout,
                ),
                apply=bool(flags.get("apply")),
            )
            return 0

    return _run(go(), settings)


COMMANDS = {
    "ab-batch": ab_batch,
    "battery": battery,
    "score-speaker": score_speaker,
    "score-prosody": score_prosody,
    "accept-model": accept_model,
    "stress-test": stress_test,
    "prune-registry": prune_registry,
}

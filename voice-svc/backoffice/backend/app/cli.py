"""Single entry point: ``voice-backoffice <command>``."""

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence

from app.api.errors import redact_secrets
from app.config import get_settings

EXIT_FAILED = 1
DEFAULT_HOST = "0.0.0.0"

# Evaluation and operational commands. They keep the JS `--flag=value` argv, which argparse would
# reject, so `main()` hands them their raw arguments (like `pipeline`).
EVALUATION_COMMANDS: dict[str, str] = {
    "ab-batch": (
        "run a blind A/B evaluation batch "
        "(--voice-id= --repeat= --text/--text-file --generate-script --script-brief= "
        "--classification-file= --classify-only --temperature= --top-p= --model= "
        "--classifier-model= --service-tier= --output-dir= --dry-run)"
    ),
    "battery": (
        "run the evaluation battery (--voice-id= --briefs=0,1,2 --label= --profile= --profile-run=)"
    ),
    "score-speaker": ("score speaker similarity for a run (--run-id= --profile= | --profile-run=)"),
    "score-prosody": "score prosody segments for runs (--runs=<id>[,<id>] --out=)",
    "accept-model": (
        "collect acceptance evidence for emotion models "
        "(--config=<set> --voice-id= --emotion=all|a,b --version= --update-registry --dry-run)"
    ),
    "stress-test": (
        "sentence-final intonation stress test "
        "(--config=<set> --voice-id= --emotion= --version= --reps=)"
    ),
    "prune-registry": ("prune the emotion model registry (--config=<set> --voice-id= --apply)"),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice-backoffice",
        description="Voice backoffice API, generation worker and operational commands.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    serve = commands.add_parser("serve", help="serve the HTTP API (contract v1)")
    serve.add_argument("--port", type=int, default=None, help="listen port (default: PORT or 8788)")
    serve.add_argument(
        "--host", default=DEFAULT_HOST, help=f"bind address (default: {DEFAULT_HOST})"
    )

    commands.add_parser("db-apply", help="apply app/db/schema/*.sql to DATABASE_URL (idempotent)")

    seed = commands.add_parser(
        "seed-voices", help="load the fixed-UUID voice seed into the ledger (no external calls)"
    )
    seed.add_argument("--dry-run", action="store_true", help="validate and print, write nothing")
    seed.add_argument(
        "--files",
        default=None,
        help="comma-separated JSON file names in resources/voice/seed-data/voices",
    )

    scripts = commands.add_parser(
        "seed-emotion-scripts",
        help="load the per-language emotion script seed into emotion_script_lines",
    )
    scripts.add_argument("--dry-run", action="store_true", help="validate and print, write nothing")
    scripts.add_argument(
        "--files",
        default=None,
        help="comma-separated JSON file names in resources/voice/seed-data/emotion-scripts",
    )

    migrate = commands.add_parser(
        "migrate-storage",
        help="copy backoffice rows and objects between databases/buckets (default: dry-run)",
    )
    migrate.add_argument("--execute", action="store_true", help="copy, then verify")
    migrate.add_argument("--verify-only", action="store_true", help="compare only, write nothing")

    commands.add_parser(
        "pipeline",
        add_help=False,
        help=(
            "run one voice generation pipeline "
            "(--config=<set> --dry-run --resume=<run-id> --stage= --select-candidate= "
            "--auto-select --run-id= --base-reference-id= --voice-actor-name= "
            "--seed-calibration-from= --rebuild-axis= --rebuild-mode= --clip-decisions= "
            "--voice-id= --language=)"
        ),
    )
    commands.add_parser(
        "worker", help="claim generation jobs and run the pipeline as child processes"
    )

    for name, summary in EVALUATION_COMMANDS.items():
        commands.add_parser(name, add_help=False, help=summary)
    return parser


PIPELINE_USAGE = """사용: voice-backoffice pipeline [--flag=value ...]

  --config=<세트>              resources/voice/config 의 설정 세트 이름
  --dry-run                    호출 계획과 예산만 출력한다 (네트워크 없음)
  --resume=<run-id>            멈춘 자리부터 재개한다
  --stage=<이름>               calibration|design-base|emotion-loop|finalize 하나만
  --select-candidate=<n> | --auto-select
  --run-id=<id>                새 런의 ID
  --base-reference-id=<id> [--voice-actor-name=<이름>]   (--resume과 함께 쓸 수 없다)
  --seed-calibration-from=<run-id>
  --rebuild-axis=<축,축> [--rebuild-mode=recollect|reclone]
  --clip-decisions=<경로>      클립 검토 결정 JSON
  --voice-id=<uuid>            원장의 Voice (러너가 넘긴다)
  --language=<태그>            새 런의 대본 언어(voices.language; 러너가 넘긴다, 없으면 ko)
                               --resume 과 함께 쓸 수 없다"""


def _pipeline(raw_args: Sequence[str]) -> int:
    from app.domain.voice.runtime_utils import serialize_error
    from app.generation.pipeline import parse_argv, pipeline_deps, run_pipeline
    from app.generation.run_state import WorkRoot

    if any(arg in ("--help", "-h") for arg in raw_args):
        print(PIPELINE_USAGE)
        return 0

    settings = get_settings()
    work = WorkRoot(settings.work_root)

    async def go() -> None:
        flags = parse_argv(raw_args)
        if flags.get("dry_run"):
            await run_pipeline(raw_args, work=work)
            return
        voice_id = flags.get("voice_id")
        async with pipeline_deps(settings, voice_id=voice_id) as deps:
            await run_pipeline(
                raw_args,
                work=work,
                deps=deps,
                api_key=settings.fish_audio_api_key_value,
            )

    try:
        asyncio.run(go())
    except Exception as error:  # noqa: BLE001 - the JS printed the message, not a traceback
        print(serialize_error(error, settings.secret_values())["message"], file=sys.stderr)
        return EXIT_FAILED
    return 0


def _worker(_args: argparse.Namespace) -> int:
    from app.domain.voice.runtime_utils import serialize_error
    from app.generation.run_state import WorkRoot
    from app.storage.components import build_storage
    from app.worker.runner import MISSING_FISH_KEY, Runner, install_signal_handlers
    from app.worker.sync import RunFiles

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    settings = get_settings()
    if not settings.fish_audio_api_key_value:
        print(MISSING_FISH_KEY, file=sys.stderr)
        return EXIT_FAILED

    async def go() -> None:
        storage = build_storage(settings)
        work = WorkRoot(settings.work_root)
        runner = Runner(
            jobs=storage.generation_jobs,
            ledger=storage.voice_ledger,
            scripts=storage.emotion_scripts,
            work=work,
            # The run's record: DB snapshot + these S3 files. The disk is a cache.
            files=RunFiles(storage.objects, work, warn=lambda line: print(line, file=sys.stderr)),
            secrets=settings.secret_values(),
        )
        install_signal_handlers(runner)
        try:
            await runner.serve()
        finally:
            await storage.close()

    try:
        asyncio.run(go())
    except Exception as error:  # noqa: BLE001 - same reporting shape as the JS runner
        print(serialize_error(error, settings.secret_values())["message"], file=sys.stderr)
        return EXIT_FAILED
    return 0


def _tolerate_unencodable_output() -> None:
    # A console code page (e.g. cp949) cannot encode every character the commands print.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    settings = get_settings()
    port = args.port if args.port is not None else settings.port
    uvicorn.run("app.main:create_app", factory=True, host=args.host, port=port)
    return 0


def _db_apply(_args: argparse.Namespace) -> int:
    from app.commands.db_apply import MISSING_DATABASE_URL, apply_schema, schema_files

    settings = get_settings()
    database_url = settings.database_url_value
    if database_url is None:
        print(MISSING_DATABASE_URL, file=sys.stderr)
        return EXIT_FAILED
    try:
        asyncio.run(apply_schema(database_url, schema_files(), out=sys.stdout))
    except Exception as error:  # noqa: BLE001 - report without a traceback that may carry the DSN
        message = redact_secrets(f"{type(error).__name__}: {error}", settings.secret_values())
        print(f"db-apply 실패: {message}", file=sys.stderr)
        return EXIT_FAILED
    return 0


def _seed_voices(args: argparse.Namespace) -> int:
    from app.commands import seed_voices
    from app.db.voice_seeds import VoiceSeedConflict

    seed_dir = seed_voices.default_seed_dir()
    try:
        files = seed_voices.select_seed_files(seed_dir, args.files)
        bundles = seed_voices.load_bundles(seed_dir, files)
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return EXIT_FAILED
    seed_voices.print_plan(bundles, dry_run=args.dry_run, out=sys.stdout)
    if args.dry_run:
        return 0

    settings = get_settings()
    database_url = settings.database_url_value
    if database_url is None:
        print(seed_voices.MISSING_DATABASE_URL, file=sys.stderr)
        return EXIT_FAILED
    try:
        results = asyncio.run(seed_voices.load_seed(database_url, bundles))
    except VoiceSeedConflict as error:
        print(str(error), file=sys.stderr)
        return EXIT_FAILED
    except Exception as error:  # noqa: BLE001 - report without a traceback that may carry the DSN
        message = redact_secrets(f"{type(error).__name__}: {error}", settings.secret_values())
        print(f"seed-voices 실패: {message}", file=sys.stderr)
        return EXIT_FAILED
    seed_voices.print_results(results, out=sys.stdout)
    return 0


def _seed_emotion_scripts(args: argparse.Namespace) -> int:
    from app.commands import seed_emotion_scripts

    seed_dir = seed_emotion_scripts.default_seed_dir()
    try:
        files = seed_emotion_scripts.select_seed_files(seed_dir, args.files)
        bundles = seed_emotion_scripts.load_bundles(seed_dir, files)
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return EXIT_FAILED
    seed_emotion_scripts.print_plan(bundles, dry_run=args.dry_run, out=sys.stdout)
    if args.dry_run:
        return 0

    settings = get_settings()
    database_url = settings.database_url_value
    if database_url is None:
        print(seed_emotion_scripts.MISSING_DATABASE_URL, file=sys.stderr)
        return EXIT_FAILED
    try:
        results = asyncio.run(seed_emotion_scripts.load_seed(database_url, bundles))
    except Exception as error:  # noqa: BLE001 - report without a traceback that may carry the DSN
        message = redact_secrets(f"{type(error).__name__}: {error}", settings.secret_values())
        print(f"seed-emotion-scripts 실패: {message}", file=sys.stderr)
        return EXIT_FAILED
    seed_emotion_scripts.print_results(results, out=sys.stdout)
    return 0


def _migrate_storage(args: argparse.Namespace) -> int:
    from app.commands.migrate_storage import (
        MigrationError,
        migration_secret_values,
        run_migration,
    )

    argv = [
        flag
        for flag, on in (("--execute", args.execute), ("--verify-only", args.verify_only))
        if on
    ]
    env = dict(os.environ)
    try:
        report = asyncio.run(run_migration(env, argv))
    except Exception as error:  # noqa: BLE001 - the legacy command printed {name, message, verification}
        failure = {
            "name": type(error).__name__,
            "message": redact_secrets(str(error), migration_secret_values(env)),
            "verification": error.verification if isinstance(error, MigrationError) else None,
        }
        print(json.dumps(failure, ensure_ascii=False, indent=2, default=str), file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "serve": _serve,
    "db-apply": _db_apply,
    "seed-voices": _seed_voices,
    "seed-emotion-scripts": _seed_emotion_scripts,
    "migrate-storage": _migrate_storage,
    "worker": _worker,
}


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # `pipeline` keeps the JS `--flag=value` argv, which argparse would reject; pass it through.
    if raw and raw[0] == "pipeline":
        _tolerate_unencodable_output()
        return _pipeline(raw[1:])
    if raw and raw[0] in EVALUATION_COMMANDS:
        from app.evaluation.commands import COMMANDS as EVALUATION

        _tolerate_unencodable_output()
        return EVALUATION[raw[0]](raw[1:])

    parser = build_parser()
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        parser.error(f"unrecognized arguments: {' '.join(unknown)}")
    _tolerate_unencodable_output()
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

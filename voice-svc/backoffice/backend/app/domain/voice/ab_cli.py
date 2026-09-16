# ruff: noqa: E501  (usage text is kept verbatim)
"""A/B batch command-line parsing and numeric range checks (pure).

Source: voice-lab/evaluation/ab/cli.mjs. Task 6 may rename flags (``--set`` -> ``--voice-id``);
this port keeps the JS contract as the reference.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from ._js import UNDEFINED, is_finite, is_integer, js_str, to_number
from .errors import VoiceDomainError

BOOLEAN_FLAGS = ["help", "dry-run", "classify-only", "generate-script"]
VALUE_FLAGS = [
    "set", "server", "text", "text-file", "repeat", "temperature", "top-p", "output-dir",
    "script-brief", "classification-file", "model", "classifier-model", "service-tier",
]  # fmt: skip

_HINTS = {
    "profiles": " (세트는 이제 --set=<이름>으로 고른다)",
    "config": " (Fish 기본값은 백엔드가 든다)",
}


def _assert_known(
    key: str,
    boolean_flags: Sequence[str] = BOOLEAN_FLAGS,
    value_flags: Sequence[str] = VALUE_FLAGS,
    hints: Mapping[str, str] = _HINTS,
) -> str:
    if key in boolean_flags or key in value_flags:
        return key
    raise VoiceDomainError(f"알 수 없는 옵션입니다: --{key}{hints.get(key, '')}")


def parse_router_cli(
    argv: Sequence[str],
    *,
    boolean_flags: Sequence[str] = BOOLEAN_FLAGS,
    value_flags: Sequence[str] = VALUE_FLAGS,
    hints: Mapping[str, str] = _HINTS,
) -> dict[str, Any]:
    """The JS ``parseRouterCli``. The flag lists are parameters so the Python ``ab-batch`` can
    swap ``--set`` for ``--voice-id`` without a second copy of the parser."""

    bare = {f"--{name}": name for name in boolean_flags if name != "help"}
    args: dict[str, Any] = {}
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--":
            pass
        elif arg in ("--help", "-h"):
            args["help"] = True
        elif arg in bare:
            args[bare[arg]] = True
        elif not arg.startswith("--"):
            raise VoiceDomainError(f"알 수 없는 인자입니다: {arg}")
        elif "=" in arg:
            equals = arg.index("=")
            key, value = arg[2:equals], arg[equals + 1 :]
            if not key or value == "":
                raise VoiceDomainError(f"{arg} 형식을 확인하세요.")
            args[_assert_known(key, boolean_flags, value_flags, hints)] = value
        else:
            key = _assert_known(arg[2:], boolean_flags, value_flags, hints)
            value = argv[index + 1] if index + 1 < len(argv) else None
            if not value or value.startswith("--"):
                raise VoiceDomainError(f"{arg} 값을 입력하세요.")
            args[key] = value
            index += 1
        index += 1
    return args


def number_option(
    args: Mapping[str, Any],
    key: str,
    fallback: Any,
    minimum: float,
    maximum: float,
    *,
    exclusive_min: bool = False,
    integer: bool = False,
) -> Any:
    """``Number(args[key])`` within range (JS coercion: ``" 2 "`` -> 2, ``"0x1"`` -> 1)."""

    raw = args.get(key, UNDEFINED)
    if raw is UNDEFINED:
        return fallback
    value = to_number(raw)
    below = value <= minimum if exclusive_min else value < minimum
    if not is_finite(value) or below or value > maximum or (integer and not is_integer(value)):
        raise VoiceDomainError(f"--{js_str(key)} 값이 허용 범위를 벗어났습니다.")
    return value


def usage_text(*, default_server: str, default_set: str) -> str:
    return f"""Fish Audio A/B batch (baseline vs routed)

Runs against the product API ({default_server}) — start it from the product repository first.
(This repo's "pnpm.cmd serve" starts the backoffice API, not the product API.)

Usage:
  node ./voice-lab/tools/run-ab-batch.mjs [options]

Options:
  --set <name>            Voice set from GET /voices (default: {default_set})
  --server <url>          Product API base URL (default: {default_server}, env EMOTION_VOICE_SERVER)
  --text <text>           Script text
  --text-file <path>      UTF-8 script file (default: ./voice-lab/assets/emotion-coverage-script.txt)
  --repeat <1..10>        A/B repetitions (default: 1)
  --temperature <0..1>    Fish sampling temperature (default: recipe evaluation_defaults)
  --top-p <0..1>          Fish nucleus sampling value, 0 excluded (default: recipe evaluation_defaults)
  --output-dir <path>     Exact result directory
  --generate-script       Generate a new 16-line script before classification
  --script-brief <text>   Scenario guidance for script generation
  --classification-file <path>
                          Use a reviewed classification JSON without OpenAI
  --classify-only         Classify without any Fish TTS calls
  --model <id>            Fish TTS model (must be in GET /voices models)
  --classifier-model <id> Classifier model (must be in GET /voices classifier_models)
  --service-tier <tier>   OpenAI processing queue: default | fast
  --dry-run               Show sentence/call plan without API calls or files
  --help                  Show this help

TTS calls Fish from this process; the request recipe comes from GET /tts/recipe on the product API.
  FISH_AUDIO_API_KEY       this repo's .env — Fish billing lands on this key
  API_TOKEN                product API bearer token (only if the product API sets one)
  OPENAI_API_KEY           needed here for --generate-script only
  RUN_CATALOG_SERVER       backoffice API that stores run records in its own Postgres + S3
"""

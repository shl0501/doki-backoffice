"""Loader, tag decoder, comparator and case runner for the Task 0 JS goldens.

Tag encoding is documented in ``tests/fixtures/parity/README.md``.
"""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from app.domain.voice._js import UNDEFINED
from app.domain.voice.errors import VoiceDomainError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "parity"
VS_ROOT = FIXTURES.parents[4]
PIPELINE_ROOT = VS_ROOT / "voice-lab"
FAKE_ROOT = "C:\\fake"
FIXED_NOW = "2001-02-03T04:05:06.789Z"


def fixed_clock() -> str:
    return FIXED_NOW


@cache
def load(rel: str) -> dict[str, Any]:
    return json.loads((FIXTURES / rel).read_text(encoding="utf-8"))


class JsError(Exception):
    """A JS ``Error`` object used as a value (``{"$error": {...}}``)."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        super().__init__(payload.get("message", ""))
        self.name = payload.get("name", "Error")
        self.message = payload.get("message", "")
        for key, value in payload.items():
            if key not in ("name", "message"):
                setattr(self, key, decode(value))


class Sequence:
    """``{"$sequence": [...]}``: returns the listed values in order, cycling."""

    def __init__(self, values: list[Any]) -> None:
        self.values = values
        self.index = 0

    def __call__(self) -> Any:
        value = self.values[self.index % len(self.values)]
        self.index += 1
        return value


_NUMS = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0": -0.0}


def decode(value: Any, keep_undefined: bool = False) -> Any:
    """Tagged JSON -> Python. Undefined object members are dropped (absent key) unless
    ``keep_undefined`` (for code that enumerates keys, like ``Object.entries``)."""

    if keep_undefined:
        return _decode_keep(value)
    if isinstance(value, list):
        return [decode(item) for item in value]
    if not isinstance(value, dict):
        return value
    if "$undefined" in value:
        return UNDEFINED
    if "$num" in value:
        return _NUMS[value["$num"]]
    if "$map" in value:
        return {decode(k): decode(v) for k, v in value["$map"]}
    if "$set" in value:
        return {decode(item) for item in value["$set"]}
    if "$date" in value:
        return datetime.fromisoformat(value["$date"].replace("Z", "+00:00"))
    if "$bytes" in value:
        return base64.b64decode(value["$bytes"])
    if "$error" in value:
        return JsError(value["$error"])
    if "$sequence" in value:
        return Sequence(value["$sequence"])
    decoded = {}
    for key, item in value.items():
        item = decode(item)
        if item is not UNDEFINED:
            decoded[key] = item
    return decoded


def normalize_path(text: str) -> str:
    pairs = [
        (str(PIPELINE_ROOT), "<PIPELINE_ROOT>"),
        (str(VS_ROOT), "<VS>"),
        (FAKE_ROOT, "<ROOT>"),
        (str(Path.cwd()), "<CWD>"),
    ]
    for source, placeholder in sorted(pairs, key=lambda pair: len(pair[0]), reverse=True):
        text = text.replace(source, placeholder)
    return text.replace("\\", "/")


def denormalize_path(text: str) -> str:
    """Placeholders found in a few inputs -> the concrete Windows paths the capture used."""

    return (
        text.replace("<PIPELINE_ROOT>", str(PIPELINE_ROOT))
        .replace("<ROOT>", FAKE_ROOT)
        .replace("/", "\\")
    )


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


Norm = Callable[[str], str]


def _tagged(expected: dict[str, Any], actual: Any, where: str, ctx: _Ctx) -> list[str] | None:
    tag = next(iter(expected))
    if tag == "$input_ref":
        index = expected[tag]
        same = ctx.args is not None and actual is ctx.args[index]
        return [] if same else [f"{where}: expected the same object as argument {index}"]
    if tag == "$undefined":
        return [] if actual is UNDEFINED else [f"{where}: expected undefined, got {actual!r}"]
    if tag == "$num":
        want = _NUMS[expected[tag]]
        if not _is_number(actual):
            return [f"{where}: expected {expected[tag]}, got {actual!r}"]
        if math.isnan(want):
            return [] if math.isnan(actual) else [f"{where}: expected NaN, got {actual!r}"]
        if actual != want or math.copysign(1, actual) != math.copysign(1, want):
            return [f"{where}: expected {expected[tag]}, got {actual!r}"]
        return []
    if tag == "$map":
        if not isinstance(actual, Mapping):
            return [f"{where}: expected a Map, got {type(actual).__name__}"]
        pairs, items = expected[tag], list(actual.items())
        if len(items) != len(pairs):
            return [f"{where}: Map size {len(items)} != {len(pairs)}"]
        problems: list[str] = []
        for i, ((ek, ev), (ak, av)) in enumerate(zip(pairs, items, strict=True)):
            problems += compare(ek, ak, f"{where}<key {i}>", ctx)
            problems += compare(ev, av, f"{where}[{ek!r}]", ctx)
        return problems
    if tag == "$set":
        if isinstance(actual, list | tuple):
            return compare(expected[tag], actual, where, ctx)
        if not isinstance(actual, set | frozenset):
            return [f"{where}: expected a Set, got {type(actual).__name__}"]
        return [] if set(expected[tag]) == actual else [f"{where}: set {actual} differs"]
    if tag == "$fn":
        return [] if callable(actual) else [f"{where}: expected a function, got {actual!r}"]
    if tag == "$bytes":
        got = base64.b64encode(actual).decode() if isinstance(actual, bytes) else actual
        return [] if got == expected[tag] else [f"{where}: bytes differ"]
    return None


@dataclass
class _Ctx:
    args: list[Any] | None
    norm: Norm


def compare(expected: Any, actual: Any, where: str, ctx: _Ctx) -> list[str]:
    """Differences between a golden value and a Python value (empty when equal)."""

    if isinstance(expected, dict) and len(expected) == 1 and next(iter(expected)).startswith("$"):
        tagged = _tagged(expected, actual, where, ctx)
        if tagged is not None:
            return tagged
    if isinstance(expected, dict):
        if not isinstance(actual, Mapping):
            return [f"{where}: expected object, got {actual!r}"]
        present = {
            k: v
            for k, v in actual.items()
            if v is not UNDEFINED and not (callable(v) and k not in expected)
        }
        problems = []
        if set(present) != set(expected):
            missing = sorted(set(expected) - set(present))
            extra = sorted(set(present) - set(expected))
            problems.append(f"{where}: keys differ (missing {missing}, extra {extra})")
        for key in expected:
            if key in present:
                problems += compare(expected[key], present[key], f"{where}.{key}", ctx)
        return problems
    if isinstance(expected, list):
        if not isinstance(actual, list | tuple):
            return [f"{where}: expected array, got {actual!r}"]
        if len(actual) != len(expected):
            return [f"{where}: length {len(actual)} != {len(expected)}: {actual!r}"]
        problems = []
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            problems += compare(e, None if a is UNDEFINED else a, f"{where}[{i}]", ctx)
        return problems
    if isinstance(expected, bool):
        ok = isinstance(actual, bool) and actual is expected
        return [] if ok else [f"{where}: expected {expected!r}, got {actual!r}"]
    if _is_number(expected):
        ok = _is_number(actual) and actual == expected
        return [] if ok else [f"{where}: expected {expected!r}, got {actual!r}"]
    if isinstance(actual, str):
        actual = ctx.norm(actual)
    if expected != actual or type(expected) is not type(actual):
        return [f"{where}: expected {expected!r}, got {actual!r}"]
    return []


def camel_to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def kwargs_of(options: Any) -> dict[str, Any]:
    """A JS options object -> keyword arguments (``perEmotionCap`` -> ``per_emotion_cap``)."""

    if options is UNDEFINED or options is None:
        return {}
    return {camel_to_snake(key): value for key, value in options.items()}


def positional(fn: Callable[..., Any]) -> Callable[[Any], Any]:
    """Positional JS call: top-level ``undefined`` arguments become ``None``."""

    return lambda args: fn(*[None if a is UNDEFINED else a for a in args])


def with_options(fn: Callable[..., Any], count: int) -> Callable[[Any], Any]:
    """``fn(a0..a{count-1}, options?)``: a trailing options object becomes keyword arguments."""

    def call(args: list[Any]) -> Any:
        head = [None if a is UNDEFINED else a for a in args[:count]]
        head += [None] * (count - len(head))
        options = args[count] if len(args) > count else UNDEFINED
        return fn(*head, **kwargs_of(options))

    return call


def named(fn: Callable[..., Any]) -> Callable[[Any], Any]:
    """``fn({ ...named })`` -> ``fn(**named)``."""

    return lambda args: fn(**kwargs_of(args[0] if args else UNDEFINED))


CheckFn = Callable[[dict[str, Any], Any, "BaseException | None"], list[str]]


@dataclass
class Spec:
    call: Callable[[Any], Any]
    paths: bool = False
    # Custom comparison (case, result, raised) -> problems, for pseudo-functions.
    check: CheckFn | None = None
    notes: list[str] = field(default_factory=list)


def error_problems(expected: Mapping[str, Any], exc: BaseException | None) -> list[str]:
    if exc is None:
        return [f"expected error {expected.get('message')!r}, nothing was raised"]
    if expected.get("js_engine_message"):
        return []
    problems = []
    name = expected.get("name", "Error")
    actual_name = getattr(exc, "name", None) or type(exc).__name__
    if name == "Error":
        if not isinstance(exc, VoiceDomainError | JsError) and actual_name != "Error":
            problems.append(f"expected a domain Error, got {type(exc).__name__}: {exc}")
    elif actual_name != name:
        problems.append(f"error name {actual_name!r} != {name!r}")
    message = getattr(exc, "message", None)
    if message is None:
        message = str(exc)
    if message != expected.get("message"):
        problems.append(f"error message {message!r} != {expected.get('message')!r}")
    for key, value in expected.items():
        if key in ("name", "message", "js_engine_message"):
            continue
        if key == "cause":
            problems += error_problems(value, exc.__cause__)
        elif getattr(exc, key, UNDEFINED) != value:
            problems.append(f"error.{key} {getattr(exc, key, UNDEFINED)!r} != {value!r}")
    return problems


def scenario_check(case: dict[str, Any], result: Any, raised: BaseException | None) -> list[str]:
    """Comparator for scenario cases: ``{"outcome": {...}, "calls": [...]}``.

    The spec's ``call`` runs the scenario and returns ``{"value", "error", "calls"}``: the value or
    the error the code under test produced, plus the ordered call log across every fake. Raising
    out of the scenario itself is always a failure — a case that expects an error records it in
    ``result["error"]``.
    """

    if raised is not None:
        return [f"unexpected {type(raised).__name__}: {raised}"]
    ctx = _Ctx(None, lambda text: text)
    problems: list[str] = []
    if "error" in case:
        problems += error_problems(case["error"], result["error"])
        if result["calls"]:
            problems.append(f"expected no calls, got {result['calls']!r}")
        return problems
    expected = case["output"]
    outcome = expected["outcome"]
    if "error" in outcome:
        problems += error_problems(outcome["error"], result["error"])
    elif result["error"] is not None:
        problems.append(f"unexpected {type(result['error']).__name__}: {result['error']}")
    else:
        problems += compare(outcome["return"], result["value"], "return", ctx)
    return problems + compare(expected["calls"], result["calls"], "calls", ctx)


def _decode_keep(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode_keep(item) for item in value]
    if isinstance(value, dict) and not any(str(key).startswith("$") for key in value):
        return {key: _decode_keep(item) for key, item in value.items()}
    return decode(value)


def run_case(spec: Spec, case: dict[str, Any]) -> list[str]:
    args = decode(case["input"], keep_undefined=getattr(spec.call, "keep_undefined", False))
    exc: BaseException | None = None
    result: Any = None
    try:
        result = spec.call(args)
    except Exception as error:  # noqa: BLE001 - the golden decides whether raising is right
        exc = error
    if spec.check is not None:
        return spec.check(case, result, exc)
    norm: Norm = (
        (lambda s: normalize_path(s.replace(FIXED_NOW, "<NOW>")))
        if spec.paths
        else (lambda s: s.replace(FIXED_NOW, "<NOW>"))
    )
    ctx = _Ctx(args if isinstance(args, list) else None, norm)
    if "error" in case:
        problems = error_problems(case["error"], exc)
        mutated = case.get("mutated_args", {})
    else:
        if exc is not None:
            return [f"unexpected {type(exc).__name__}: {exc}"]
        output = case["output"]
        if isinstance(output, dict) and set(output) == {"return", "mutated_args"}:
            problems = compare(output["return"], result, "return", ctx)
            mutated = output["mutated_args"]
        else:
            return compare(output, result, "output", ctx)
    arg_ctx = _Ctx(None, norm)
    for index, value in mutated.items():
        problems += compare(value, args[int(index)], f"arg{index}", arg_ctx)
    return problems

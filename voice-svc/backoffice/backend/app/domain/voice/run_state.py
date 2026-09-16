"""Run ``state.json`` schema, budget accounting and config-path resolution (pure parts).

Source: voice-lab/generation/run-state.mjs. File I/O (save/load) belongs to app.generation
(Task 5); roots are passed in instead of the old ``PIPELINE_ROOT`` constant.
"""

import os
import re
from collections.abc import Callable, Mapping
from types import ModuleType
from typing import Any

from ._js import Clock, js_str, node_join, prop, to_number, truthy, utc_now_iso
from .emotion_map import EMOTION_IDS
from .errors import VoiceDomainError

STAGES = ["calibration", "design-base", "emotion-loop", "finalize"]

_LEGACY_CONFIG_NAME = re.compile(r"pipeline-config\.[A-Za-z0-9_-]+\.json")


class BudgetExceededError(VoiceDomainError):
    name = "BudgetExceededError"

    def __init__(self, kind: str, cap: Any) -> None:
        super().__init__(
            f"예산 초과: {kind} 캡({js_str(cap)})에 도달했습니다. "
            "--resume으로 재개하기 전에 config 예산을 검토하세요."
        )
        self.kind = kind


def create_state(run_id: str, config_path: Any, *, clock: Clock = utc_now_iso) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_id,
        "config_path": config_path,
        "created_at": clock(),
        "updated_at": None,
        "stage": "calibration",
        "status": "running",
        "note": None,
        "budget": {"tts_calls": 0, "voice_design_requests": 0, "model_creates": 0},
        "calibration": None,
        "design": None,
        "emotions": dict.fromkeys(EMOTION_IDS),
    }


def state_path(run_id: str, *, root: str) -> str:
    """``<root>/state/<run_id>/state.json`` — the file the worker watches."""

    return node_join(root, "state", run_id, "state.json")


def run_dir(run_id: str, *, root: str) -> str:
    return node_join(root, "runs", run_id)


def _resolve(pathmod: ModuleType, cwd: str | None, path: str) -> str:
    return pathmod.normpath(pathmod.join(cwd if cwd is not None else os.getcwd(), path))


def remap_legacy_config_path(
    path: str, config_root: str, *, cwd: str | None = None, pathmod: ModuleType = os.path
) -> str:
    """A ``pipeline-config.<set>.json`` directly under ``config_root`` (old layout) maps to
    ``<config_root>/generation/config/``; anything else is returned resolved."""

    absolute = _resolve(pathmod, cwd, path)
    if pathmod.dirname(absolute) != _resolve(pathmod, cwd, config_root):
        return absolute
    name = pathmod.basename(absolute)
    if not _LEGACY_CONFIG_NAME.fullmatch(name):
        return absolute
    return pathmod.normpath(pathmod.join(config_root, "generation", "config", name))


def resolve_config_path(
    flags: Mapping[str, Any],
    *,
    load_state: Callable[[str], Mapping[str, Any]],
    default_path: str,
    config_root: str,
    cwd: str | None = None,
    pathmod: ModuleType = os.path,
) -> str:
    """Priority: ``--config`` > the resumed run's ``state.config_path`` > ``default_path``."""

    if truthy(prop(flags, "config")):
        resolved = _resolve(pathmod, cwd, js_str(flags["config"]))
        return remap_legacy_config_path(resolved, config_root, cwd=cwd, pathmod=pathmod)
    if truthy(prop(flags, "resume")):
        state_config_path = prop(load_state(js_str(flags["resume"])), "config_path")
        if truthy(state_config_path):
            return remap_legacy_config_path(
                state_config_path, config_root, cwd=cwd, pathmod=pathmod
            )
    return default_path


def consume_budget(
    state: dict[str, Any], config: Mapping[str, Any], kind: str, amount: float = 1
) -> Any:
    """Add ``amount`` to ``state.budget[kind]``; raises (state unchanged) past the config cap."""

    cap = prop(config["budget"], kind)
    total = to_number(prop(state["budget"], kind)) + amount
    cap_number = to_number(cap)
    if total == total and cap_number == cap_number and total > cap_number:
        raise BudgetExceededError(kind, cap)
    state["budget"][kind] = total
    return total

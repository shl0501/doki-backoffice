"""The object every stage receives: config, live state, work root, ports and the log line.

Source: the ``ctx`` literal built in voice-lab/generation/run-pipeline.mjs ``main()``.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from app.domain.voice._js import UNDEFINED, Clock, utc_now_iso
from app.generation.ports import PipelineDeps
from app.generation.run_state import WorkRoot, consume_budget
from app.generation.workspace import ensure_directory
from app.resources import VOICE_RESOURCES, resource_path


@dataclass
class RunContext:
    config: dict[str, Any]
    state: dict[str, Any]
    work: WorkRoot
    deps: PipelineDeps
    select_candidate: Any = UNDEFINED
    auto_select: bool = False
    out: TextIO = field(default_factory=lambda: sys.stdout)
    clock: Clock = utc_now_iso
    resources_root: Path = VOICE_RESOURCES

    def __post_init__(self) -> None:
        ensure_directory(self.run_dir)

    # -- paths ------------------------------------------------------------------------------

    @property
    def run_dir(self) -> str:
        return str(self.work.run_dir(self.state["run_id"]))

    def rel(self, path: str | Path) -> str:
        """Form to store in ``state.json``."""

        return self.work.rel(path)

    def abs(self, stored: Any) -> str:
        """Resolve a path read back out of ``state.json``."""

        return self.work.abs(stored)

    def resource(self, relative: str) -> Path:
        """A config-relative asset/artifact path under ``resources/voice/``."""

        return resource_path(relative, root=self.resources_root)

    # -- state ------------------------------------------------------------------------------

    def save(self) -> dict[str, Any]:
        return self.work.save_state(self.state, now=self.clock())

    def consume(self, kind: str, amount: float = 1) -> Any:
        return consume_budget(self.state, self.config, kind, amount)

    # -- logging ----------------------------------------------------------------------------

    def log(self, message: Any) -> None:
        print(f"[{self.state.get('stage')}] {message}", file=self.out, flush=True)

    def say(self, message: Any) -> None:
        """A pipeline-level line (no stage prefix), as ``console.log`` produced in ``main()``."""

        print(message, file=self.out, flush=True)


def loop_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    return config["emotion_loop"]

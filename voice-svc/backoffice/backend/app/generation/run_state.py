"""``state.json`` on disk: the work root layout, atomic writes, loading and path portability.

Source: voice-lab/generation/run-state.mjs (the I/O half; the schema, the budget accounting and
the config-path priority are pure and live in :mod:`app.domain.voice.run_state`).

Two intentional changes from the JS:

* **Every stored path is relative to the work root.** The JS wrote absolute paths of the machine
  that produced the run, so a state file could not move between machines or between an operator
  PC and a container. :class:`WorkRoot` writes ``runs/<run-id>/…`` and resolves it against the
  *current* root on the way out. The schema the frontend reads is unchanged; the strings are
  just shorter. An already absolute path (a state file written before this change) is kept.
* **The config is a set name, not a free path.** ``state.config_path`` stores the resources
  relative ``config/pipeline-config.<set>.json``; resuming re-resolves the set through the
  allowlist in :mod:`app.resources`, so a state file cannot point the pipeline at another file.
"""

import json
import os
import uuid
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from app.domain.voice.run_state import (
    STAGES,
    BudgetExceededError,
    consume_budget,
    create_state,
)
from app.resources import VOICE_RESOURCES, ResourceError, config_path_for, config_set_of

__all__ = [
    "BudgetExceededError",
    "STAGES",
    "WorkRoot",
    "consume_budget",
    "create_state",
    "resolve_config_set",
    "state_config_path",
]

STATE_FILE = "state.json"


def state_config_path(set_name: str) -> str:
    """What ``state.config_path`` holds — relative to ``resources/voice/``."""

    return f"config/pipeline-config.{set_name}.json"


def resolve_config_set(
    flags: Mapping[str, Any],
    state: Mapping[str, Any] | None,
    *,
    default: str,
    resources_root: Path = VOICE_RESOURCES,
) -> str:
    """``--config`` > the resumed run's ``state.config_path`` > ``default``.

    Same priority as the JS ``resolveConfigPath``; the value is a set name rather than a path.
    """

    raw = flags.get("config")
    if raw not in (None, False):
        if raw is True:
            raise ResourceError("--config=<세트 이름>이 필요합니다.")
        name = config_set_of(str(raw)) or str(raw)
        # Allowlist check here, so a bad name fails before any work.
        config_path_for(name, root=resources_root)
        return name
    if state is not None:
        stored = state.get("config_path")
        if stored:
            name = config_set_of(str(stored))
            if name is None:
                raise ResourceError(f"state.config_path에서 설정 세트를 읽지 못했습니다: {stored}")
            config_path_for(name, root=resources_root)
            return name
    return default


class WorkRoot:
    """Runtime scratch root (``VOICE_WORK_ROOT``, default ``<repo>/.voice-work``).

    Layout::

        <root>/state/<run-id>/state.json   the file the worker watches
        <root>/runs/<run-id>/…             stage outputs (audio, centroids, reports)
        <root>/runs/<run-id>/.work/…       scratch, removed when a stage succeeds
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"WorkRoot({str(self.root)!r})"

    # -- layout -----------------------------------------------------------------------------

    def state_dir(self, run_id: str) -> Path:
        return self.root / "state" / str(run_id)

    def state_path(self, run_id: str) -> Path:
        return self.state_dir(run_id) / STATE_FILE

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(run_id)

    def known_run_ids(self) -> list[str]:
        directory = self.root / "state"
        if not directory.is_dir():
            return []
        return sorted(
            entry.name for entry in directory.iterdir() if (entry / STATE_FILE).is_file()
        )

    # -- portable paths ---------------------------------------------------------------------

    def rel(self, path: str | Path) -> str:
        """Store this path in ``state.json``: root-relative with forward slashes.

        A path outside the work root is stored as-is — nothing the pipeline creates lands there,
        but a caller that points at one still gets a usable state file.
        """

        absolute = Path(path)
        try:
            return PurePosixPath(absolute.resolve().relative_to(self.root)).as_posix()
        except ValueError:
            return str(path).replace("\\", "/")

    def abs(self, stored: Any) -> str:
        """Resolve a stored path against *this* root. Absolute input is returned unchanged."""

        text = str(stored).replace("\\", "/")
        candidate = Path(text)
        if candidate.is_absolute():
            return str(candidate)
        return str(self.root / candidate)

    # -- state file -------------------------------------------------------------------------

    def save_state(self, state: dict[str, Any], *, now: str | None = None) -> dict[str, Any]:
        """Stamp ``updated_at`` and write atomically (temp file in the same directory + rename)."""

        from app.domain.voice._js import utc_now_iso  # noqa: PLC0415 - avoid an import cycle

        state["updated_at"] = now if now is not None else utc_now_iso()
        self.write_state_file(self.state_path(state["run_id"]), state)
        return state

    @staticmethod
    def write_state_file(path: str | Path, state: Mapping[str, Any]) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f"{target.name}.{os.getpid()}.{uuid.uuid4()}.tmp")
        try:
            temporary.write_text(
                json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    def load_state(self, run_id: str) -> dict[str, Any]:
        return json.loads(self.state_path(run_id).read_text(encoding="utf-8"))

"""Scratch workspace under a run directory.

Source: voice-lab/generation/workspace.mjs. ``.work/`` holds wav conversions, embeddings and
prosody measurements; each stage removes its own subtree on success and leaves it behind on
failure so a human can look at what the gate saw.
"""

import shutil
from pathlib import Path

from app.domain.voice.stage_helpers import work_directory

__all__ = ["clean_work_directory", "ensure_directory", "work_directory"]


def ensure_directory(path: str | Path) -> str:
    """``mkdir -p`` returning the path, like the JS ``ensureDirectory``."""

    Path(path).mkdir(parents=True, exist_ok=True)
    return str(path)


def clean_work_directory(path: str | Path) -> None:
    """Remove the subtree; a missing directory is not an error (``rm -rf``)."""

    shutil.rmtree(Path(path), ignore_errors=True)

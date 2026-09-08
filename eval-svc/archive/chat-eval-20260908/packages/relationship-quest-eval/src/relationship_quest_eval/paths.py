"""Repository- and package-root resolution for the evaluation harness.

The harness reads git-authored content (`data/`), evaluation datasets
(`data/evaluation`), judge definitions (`data/evaluators`) and dotenv files from
the *repository* root. Since the split into `packages/relationship-quest-eval`
that root is no longer an ancestor at a fixed depth, so every path derivation
goes through this module instead of `Path(__file__).parents[n]`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT_ENV = "RQC_REPO_ROOT"
_ROOT_PROJECT_MARKER = 'name = "relationship-quest-chat"'
ENV_EVAL_FILENAME = ".env.eval"
ENV_FALLBACK_FILENAME = ".env"


class RepoRootNotFound(RuntimeError):
    """The serving repository root could not be located."""


def repo_root() -> Path:
    """Return the repository root (the directory holding the serving pyproject)."""

    override = os.environ.get(REPO_ROOT_ENV)
    if override:
        root = Path(override).expanduser().resolve()
        if not (root / "pyproject.toml").is_file():
            raise RepoRootNotFound(f"{REPO_ROOT_ENV}={override!r} has no pyproject.toml")
        return root
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file() and _ROOT_PROJECT_MARKER in pyproject.read_text(encoding="utf-8"):
            return candidate
    raise RepoRootNotFound(
        "could not find the relationship-quest-chat repository root above "
        f"{here}; set {REPO_ROOT_ENV} explicitly"
    )


def eval_package_root() -> Path:
    """Return `packages/relationship-quest-eval` (this distribution's root)."""

    return Path(__file__).resolve().parents[2]


def load_evaluation_env(root: Path | None = None) -> Path | None:
    """Load `.env.eval` (preferred) or `.env` (fallback, with a warning) from ``root``.

    Evaluation runs must use their own Langfuse project and provider keys —
    see docs/evaluations/evaluation-environment-policy.md. Returns the file that
    was loaded, or None when neither exists.
    """

    base = root if root is not None else repo_root()
    preferred = base / ENV_EVAL_FILENAME
    fallback = base / ENV_FALLBACK_FILENAME
    if preferred.is_file():
        load_dotenv(preferred)
        return preferred
    if fallback.is_file():
        print(
            f"warning: {ENV_EVAL_FILENAME} not found under {base}; falling back to "
            f"{ENV_FALLBACK_FILENAME}. Evaluation runs should use their own keys "
            "(docs/evaluations/evaluation-environment-policy.md).",
            file=sys.stderr,
        )
        load_dotenv(fallback)
        return fallback
    return None


__all__ = [
    "ENV_EVAL_FILENAME",
    "ENV_FALLBACK_FILENAME",
    "REPO_ROOT_ENV",
    "RepoRootNotFound",
    "eval_package_root",
    "load_evaluation_env",
    "repo_root",
]

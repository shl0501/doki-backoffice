"""Evaluation-owned configuration and packaged-resource paths."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

EVAL_ROOT_ENV = "RELATIONSHIP_QUEST_EVAL_ROOT"
ENV_EVAL_FILENAME = ".env.eval"
_PROJECT_MARKER = 'name = "relationship-quest-eval"'
_LANGFUSE_CREDENTIAL_NAMES = (
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_BASE_URL",
)


class EvaluationRootNotFound(RuntimeError):
    """Raised when an explicitly configured evaluation root is unusable."""


class EvaluationEnvironmentError(RuntimeError):
    """Raised when an explicitly selected evaluation environment is incomplete."""


def package_root() -> Path:
    """Return the installed Python package directory."""

    return Path(__file__).resolve().parent


def package_resource_path(*parts: str) -> Path:
    """Resolve immutable resources shipped in the evaluation wheel."""

    return package_root().joinpath("resources", *parts)


def eval_project_root() -> Path:
    """Return the independent evaluation project root, never a chat checkout."""

    override = os.environ.get(EVAL_ROOT_ENV)
    if override:
        root = Path(override).expanduser().resolve()
        pyproject = root / "pyproject.toml"
        if not pyproject.is_file() or _PROJECT_MARKER not in pyproject.read_text(
            encoding="utf-8"
        ):
            raise EvaluationRootNotFound(
                f"{EVAL_ROOT_ENV}={override!r} is not a relationship-quest-eval project"
            )
        return root
    for candidate in package_root().parents:
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file() and _PROJECT_MARKER in pyproject.read_text(encoding="utf-8"):
            return candidate
    raise EvaluationRootNotFound(
        f"could not locate the evaluation project above {package_root()}; "
        f"set {EVAL_ROOT_ENV} when a source checkout is required"
    )


def repo_root() -> Path:
    """Compatibility name for the evaluation project root."""

    return eval_project_root()


def load_evaluation_env(
    root: Path | None = None, *, env_file: Path | None = None
) -> Path | None:
    """Load only an explicitly selected evaluation dotenv file.

    Passing ``root`` selects ``root/.env.eval`` for compatibility. With neither
    argument, no filesystem discovery occurs. A generic ``.env`` is never read.
    The selected file must contain all three Langfuse credentials; after validation,
    its values replace conflicting ambient values as one atomic credential source.
    """

    selected = Path(env_file) if env_file is not None else None
    if selected is None and root is not None:
        selected = Path(root) / ENV_EVAL_FILENAME
    if selected is None or not selected.is_file():
        return None
    values = dotenv_values(selected, interpolate=False)
    missing = [name for name in _LANGFUSE_CREDENTIAL_NAMES if not values.get(name)]
    if missing:
        raise EvaluationEnvironmentError(
            f"evaluation env file {selected} is missing explicit credentials: "
            + ", ".join(missing)
        )
    for name, value in values.items():
        if value is not None:
            os.environ[name] = value
    return selected


__all__ = [
    "ENV_EVAL_FILENAME",
    "EVAL_ROOT_ENV",
    "EvaluationEnvironmentError",
    "EvaluationRootNotFound",
    "eval_project_root",
    "load_evaluation_env",
    "package_resource_path",
    "package_root",
    "repo_root",
]

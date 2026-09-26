"""Locations of files shipped with the backend.

``app/db/schema`` lives inside the package. ``resources/`` sits next to ``app/`` in the project
(the API image copies it to ``/app/resources``; the project is installed in editable mode, so the
path resolves from the source tree in both places).

``resources/voice/`` holds what the generation pipeline reads, copied out of ``voice-lab/``:

===========================  ====================================
``config/``                  ``pipeline-config.<set>.json``
``artifacts/``               ``emotion-voices.<set>.json`` (finalize writes here)
``assets/``                  scripts the stages read
``data/emotion-reference/``  the acceptance reference corpus
``seed-data/voices/``        the fixed-UUID ledger seed (Task 2)
===========================  ====================================

Config-relative fields (``base.script_file``, ``emotion_loop.script_file`` /
``validation_file`` / ``signature_file``, ``calibration.artifact`` and ``output_file``) resolve
against ``resources/voice/``. A legacy ``generation/`` prefix (the voice-lab layout, still written
into the committed config files) is dropped, so ``generation/artifacts/x.json`` lands in
``artifacts/x.json``.
"""

import json
import ntpath
import re
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = Path(__file__).resolve().parent / "db" / "schema"
RESOURCES_ROOT = BACKEND_ROOT / "resources"
VOICE_RESOURCES = RESOURCES_ROOT / "voice"
VOICE_SEED_DIR = VOICE_RESOURCES / "seed-data" / "voices"
EMOTION_SCRIPT_SEED_DIR = VOICE_RESOURCES / "seed-data" / "emotion-scripts"

VOICE_CONFIG_DIR = VOICE_RESOURCES / "config"
VOICE_ARTIFACT_DIR = VOICE_RESOURCES / "artifacts"
VOICE_ASSET_DIR = VOICE_RESOURCES / "assets"

DEFAULT_CONFIG_SET = "1ai"

CONFIG_SET_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
_CONFIG_FILE_PATTERN = re.compile(r"pipeline-config\.([A-Za-z0-9_-]+)\.json")

# Legacy voice-lab prefixes still present in the committed config files.
_LEGACY_PREFIXES = ("generation/",)


class ResourceError(ValueError):
    """A config set name or resource path that the backend will not resolve."""


def config_path_for(set_name: str, *, root: Path | None = None) -> Path:
    """``resources/voice/config/pipeline-config.<set>.json``.

    The name is never a path: it must match :data:`CONFIG_SET_PATTERN` and the file must exist,
    so a job or an operator cannot point the pipeline at an arbitrary file.
    """

    directory = (root or VOICE_RESOURCES) / "config"
    if not isinstance(set_name, str) or not CONFIG_SET_PATTERN.fullmatch(set_name):
        raise ResourceError(
            f"설정 세트 이름 형식이 잘못되었습니다: {set_name!r} (영숫자·하이픈·밑줄만)"
        )
    path = directory / f"pipeline-config.{set_name}.json"
    if not path.is_file():
        available = ", ".join(available_config_sets(root=root)) or "없음"
        raise ResourceError(f"설정 세트가 없습니다: {set_name} (가진 것: {available})")
    return path


def available_config_sets(*, root: Path | None = None) -> list[str]:
    """Every ``pipeline-config.<set>.json`` in the resources directory, sorted."""

    directory = (root or VOICE_RESOURCES) / "config"
    if not directory.is_dir():
        return []
    names = []
    for entry in directory.iterdir():
        match = _CONFIG_FILE_PATTERN.fullmatch(entry.name)
        if match and entry.is_file():
            names.append(match.group(1))
    return sorted(names)


PROFILES_FILE = "profiles.json"


def generation_profiles(*, root: Path | None = None) -> list[dict[str, object]]:
    """Every shipped config set as a **generation profile**: name, label, description, ``new_jobs``.

    A set is a policy for how the pipeline runs (promotion, human review, budgets); the voice comes
    from the job. ``config/profiles.json`` names the sets and marks the ones a new job may use —
    the rest are the old per-actor sets (``1ai``·``3ai``) kept for resuming their runs. A set the
    registry does not mention is listed by its bare name with ``new_jobs`` off.
    """

    directory = (root or VOICE_RESOURCES) / "config"
    registry: dict[str, dict[str, object]] = {}
    path = directory / PROFILES_FILE
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8")).get("profiles") or {}
        registry = {str(key): value for key, value in raw.items() if isinstance(value, dict)}
    profiles = []
    for name in available_config_sets(root=root):
        entry = registry.get(name, {})
        profiles.append(
            {
                "name": name,
                "label": str(entry.get("label") or name),
                "description": str(entry.get("description") or ""),
                "new_jobs": bool(entry.get("new_jobs", False)),
            }
        )
    # New-job profiles first, in the registry's order; the rest after, by name.
    order = {name: index for index, name in enumerate(registry)}
    profiles.sort(
        key=lambda p: (not p["new_jobs"], order.get(str(p["name"]), len(order)), p["name"])
    )
    return profiles


def config_set_of(config_path: str) -> str | None:
    """The set name inside a ``pipeline-config.<set>.json`` path, whatever directory it names."""

    match = _CONFIG_FILE_PATTERN.fullmatch(Path(str(config_path).replace("\\", "/")).name)
    return match.group(1) if match else None


def strip_legacy_prefix(relative: str) -> str:
    """``generation/artifacts/x.json`` -> ``artifacts/x.json`` (the voice-lab directory layout)."""

    text = str(relative).replace("\\", "/")
    for prefix in _LEGACY_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text


def resource_path(relative: str, *, root: Path | None = None) -> Path:
    """Resolve a config-relative path against ``resources/voice/``, refusing to escape it."""

    base = (root or VOICE_RESOURCES).resolve()
    text = strip_legacy_prefix(relative)
    if not text:
        raise ResourceError("리소스 경로가 비어 있습니다.")
    # An anchored path ("/x") is not "absolute" on win32, so check the text as well.
    if text.startswith("/") or ntpath.splitdrive(text)[0] or Path(text).is_absolute():
        raise ResourceError(f"리소스 경로가 잘못되었습니다: {relative!r}")
    candidate = Path(text)
    if ".." in candidate.parts:
        raise ResourceError(f"리소스 경로가 잘못되었습니다: {relative!r}")
    return base / candidate

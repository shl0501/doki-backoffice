"""The run's files in S3 — the worker's disk is a cache, not the record.

A run is ``state.json`` plus the files it points at by work-root-relative path (clips the clones
are built from, centroids the gates score against, gate clips) and the per-set caches that spare
Fish a second bill (``runs/acceptance-<set>/``, ``runs/stress-<set>-…/``). The state already
reaches the DB (``generation_jobs.snapshot``); this module does the same for the files:

* :meth:`RunFiles.push` uploads what is new or changed since the last push (size + mtime) to
  ``generation-work/<path under the work root>``. The worker calls it on every report tick and
  once more when the child exits. A failed upload is one console line — the run goes on.
* :meth:`RunFiles.pull` is the resume side: every key under the run's (and the caches') prefix
  that is missing on this disk is downloaded to the same relative path.
* :func:`restore_state` writes the DB copy back as ``state.json`` when this disk has none.

With both, a resume works on a fresh container or another worker; nothing needs a shared disk.
Scratch (``runs/<run>/.work/``) and the model cache (``hf-cache/``) never leave the disk.
"""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from app.generation.run_state import WorkRoot

WORK_PREFIX = "generation-work/"
SCRATCH_DIR = ".work"
# Per-set caches under runs/ that later runs reuse (evidence collection is hashed per file).
CACHE_DIR_PREFIXES = ("acceptance-", "stress-")

_CONTENT_TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".json": "application/json",
    ".md": "text/markdown; charset=utf-8",
    ".png": "image/png",
    ".log": "text/plain; charset=utf-8",
}


def work_key(relative: str) -> str:
    """``generation-work/<path relative to the work root, forward slashes>``."""

    return WORK_PREFIX + relative.replace("\\", "/").lstrip("/")


def content_type_for(path: Path) -> str:
    return _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")


def strip_screen_fields(value: Any) -> Any:
    """The snapshot copy carries ``object_key`` grafts for the screen; the state file never did."""

    if isinstance(value, dict):
        return {
            key: strip_screen_fields(item) for key, item in value.items() if key != "object_key"
        }
    if isinstance(value, list):
        return [strip_screen_fields(item) for item in value]
    return value


def restore_state(work: WorkRoot, run_id: str, state: Any) -> bool:
    """Write the DB copy as this run's ``state.json`` when the disk has none.

    ``True`` if it wrote the file.
    """

    path = work.state_path(run_id)
    if path.is_file() or not isinstance(state, dict):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(strip_screen_fields(state), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return True


class RunFiles:
    def __init__(self, objects: Any, work: WorkRoot, *, warn: Callable[[str], None]) -> None:
        self.objects = objects
        self.work = work
        self.warn = warn

    # -- what belongs to a run ----------------------------------------------------------------

    def _files_under(self, directory: Path) -> Iterator[Path]:
        if not directory.is_dir():
            return
        for path in directory.rglob("*"):
            if not path.is_file():
                continue
            if SCRATCH_DIR in path.relative_to(directory).parts:
                continue
            yield path

    def _cache_dirs(self) -> list[Path]:
        runs = self.work.root / "runs"
        if not runs.is_dir():
            return []
        return [
            entry
            for entry in runs.iterdir()
            if entry.is_dir() and entry.name.startswith(CACHE_DIR_PREFIXES)
        ]

    def local_files(self, run_id: str) -> Iterator[Path]:
        yield from self._files_under(self.work.run_dir(run_id))
        # runner.log and clip-decisions.json; state.json itself travels as the DB snapshot.
        for path in self._files_under(self.work.state_dir(run_id)):
            if path.name != "state.json" and not path.name.endswith(".tmp"):
                yield path
        for cache in self._cache_dirs():
            yield from self._files_under(cache)

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.work.root).as_posix()

    # -- push / pull ----------------------------------------------------------------------------

    async def push(self, run_id: str, seen: dict[str, tuple[int, float]]) -> int:
        """Upload new or changed files. Returns the number of failed uploads (0 = in sync)."""

        failures = 0
        for path in list(self.local_files(run_id)):
            try:
                stat = path.stat()
            except OSError:
                continue  # removed between listing and stat (a stage cleaning up)
            signature = (stat.st_size, stat.st_mtime)
            relative = self._relative(path)
            if seen.get(relative) == signature:
                continue
            try:
                await self.objects.put_bytes(
                    work_key(relative), path.read_bytes(), content_type_for(path)
                )
                seen[relative] = signature
            except Exception as error:  # noqa: BLE001 - a missed upload is retried next tick
                failures += 1
                self.warn(f"런 파일 업로드 실패 ({relative}): {error}")
        return failures

    def _prefixes(self, run_id: str) -> list[str]:
        return [
            work_key(f"runs/{run_id}/"),
            work_key(f"state/{run_id}/"),
            *(work_key(f"runs/{prefix}") for prefix in CACHE_DIR_PREFIXES),
        ]

    async def stored(self, run_id: str) -> dict[str, int]:
        """Work-root-relative path → size of what S3 already holds for this run and the caches."""

        relatives: dict[str, int] = {}
        for prefix in self._prefixes(run_id):
            for key, size in (await self.objects.list_keys(prefix)).items():
                relatives[key[len(WORK_PREFIX):]] = size
        return relatives

    async def pull(self, stored: dict[str, int]) -> int:
        """Download every stored file this disk lacks. Returns how many were downloaded."""

        downloaded = 0
        for relative in sorted(stored):
            target = (self.work.root / relative).resolve()
            if self.work.root not in target.parents or target.is_file():
                continue  # outside the work root (never written that way) or already here
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".part")
            temporary.write_bytes(await self.objects.get_bytes(work_key(relative)))
            temporary.replace(target)
            downloaded += 1
        return downloaded

    def seen_from(self, run_id: str, stored: dict[str, int]) -> dict[str, tuple[int, float]]:
        """Local files that S3 already holds count as pushed, so a job does not re-upload the
        shared caches. A local file S3 lacks or holds at another size (changed after its last push,
        then a crash) stays unseen and goes up."""

        seen: dict[str, tuple[int, float]] = {}
        for path in self.local_files(run_id):
            relative = self._relative(path)
            stat = path.stat()
            if stored.get(relative) == stat.st_size:
                seen[relative] = (stat.st_size, stat.st_mtime)
        return seen

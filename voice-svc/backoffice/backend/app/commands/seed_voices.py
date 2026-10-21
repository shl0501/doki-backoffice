"""``seed-voices``: fixed-UUID seed → voice ledger (port of ``commands/seed-voices.mjs``).

Creates the voices the product repository's seed v4 publishes (1-ai, 3-ai, 4-ai, 1-en, 1-ja and
the base-only ko-F-1…10 · ko-M-1…5) with the SAME
UUIDs: voice, baseline, emotion definitions, approved emotion models and the version-1
publication record. No external API calls. Existing rows that differ from the seed are never
overwritten; the whole load rolls back instead. ``--dry-run`` validates and prints the plan
without touching the database.
"""

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from app.db.voice_seeds import SeedBundle
from app.domain.js_values import js_string
from app.domain.voice.seed import validate_voice_seed
from app.resources import VOICE_SEED_DIR

FILE_NAME = re.compile(r"[\w.-]+\.json", re.ASCII)
BAD_FILES_ARG = "--files에는 seed-data/voices 안의 JSON 파일명만 지정할 수 있습니다."
MISSING_DATABASE_URL = "DATABASE_URL이 없습니다. 저장소 루트 .env를 확인하세요."


class SeedCommandError(ValueError):
    pass


def select_seed_files(seed_dir: Path, files_arg: str | None) -> list[str]:
    if files_arg:
        files = [name.strip() for name in files_arg.split(",") if name.strip()]
    else:
        files = sorted(path.name for path in seed_dir.iterdir() if path.name.endswith(".json"))
    if any(FILE_NAME.fullmatch(name) is None for name in files):
        raise SeedCommandError(BAD_FILES_ARG)
    return files


def load_bundles(seed_dir: Path, files: Sequence[str]) -> list[SeedBundle]:
    """Read and validate every file; the same UUID used twice anywhere is an error."""

    identities: dict[str, str] = {}

    def claim(identifier: Any, owner: str) -> None:
        key = js_string(identifier)
        previous = identities.get(key)
        if previous:
            raise SeedCommandError(f"Seed UUID가 중복됩니다: {key} ({previous}, {owner})")
        identities[key] = owner

    bundles = []
    for name in files:
        config = validate_voice_seed(json.loads((seed_dir / name).read_text(encoding="utf-8")))
        claim(config["voice_id"], f"{name}:voice")
        claim(config["baseline"]["id"], f"{name}:baseline")
        claim(config["publication"]["id"], f"{name}:publication")
        claim(config["publication"]["voice_version_id"], f"{name}:publication.voice_version_id")
        for entry in config["emotions"]:
            claim(entry["id"], f"{name}:{entry['emotion']}:emotion")
            claim(entry["model"]["id"], f"{name}:{entry['emotion']}:model")
        bundles.append(SeedBundle(file=name, config=config))
    return bundles


def print_plan(bundles: Sequence[SeedBundle], *, dry_run: bool, out: TextIO) -> None:
    heading = "검증 완료 (dry-run — 아무것도 쓰지 않는다)" if dry_run else "적재 시작"
    print(f"\n백오피스 Voice 원장 Seed {heading}\n", file=out)
    for bundle in bundles:
        config = bundle.config
        publication = config["publication"]
        emotions = config["emotions"]
        print(f"  Voice {config['name']} → {config['voice_id']} ({bundle.file})", file=out)
        print(
            f"    published v{publication['version']} → 제품 API voice_version_id "
            f"{publication['voice_version_id']}",
            file=out,
        )
        names = ", ".join(entry["emotion"] for entry in emotions)
        print(f"    감정 {len(emotions)}개 — {names}", file=out)
    total = sum(len(bundle.config["emotions"]) for bundle in bundles)
    print(f"\n  합계 Voice {len(bundles)} · 감정 {total}", file=out)
    print(
        "  외부 API 호출 0 (Fish·제품 API 를 부르지 않는다 — 제품 API 쪽 발행본은 제품 저장소의 "
        "seed 가 만든다)\n",
        file=out,
    )


def print_results(results: Sequence[dict[str, Any]], *, out: TextIO) -> None:
    for result in results:
        verb = "생성" if result["created"] else "검증"
        print(
            f"  {verb} {result['name']} → {result['id']} "
            f"(published v{result['version']}, 감정 {result['emotions']})",
            file=out,
        )
    print("\n완료. 원장 확인: GET /api/v1/voices\n", file=out)


def default_seed_dir() -> Path:
    return VOICE_SEED_DIR


async def load_seed(database_url: str, bundles: Sequence[SeedBundle]) -> list[dict[str, Any]]:
    """Seed through a one-connection pool, then close it."""

    from app.db.session import Database
    from app.db.voice_seeds import seed_voice_bundles

    database = Database.from_url(database_url, pool_size=1)
    try:
        return await seed_voice_bundles(database, bundles)
    finally:
        await database.dispose()

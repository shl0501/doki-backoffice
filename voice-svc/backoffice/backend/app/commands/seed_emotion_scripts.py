"""``seed-emotion-scripts``: per-language emotion script seed → ``emotion_script_lines``.

Mirrors ``seed-voices``: validate every file first (every line passes the admin rules, all six
axes present), print the plan, then verify-or-insert in one transaction. ``--dry-run`` writes
nothing. Re-running is safe — present lines are verified, and position/enabled are left to the
admin.
"""

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from app.db.emotion_script_rules import validate_language, validate_script_line
from app.db.emotion_script_seeds import ScriptSeedBundle, seed_lines
from app.domain.voice.emotion_map import EMOTION_IDS
from app.resources import EMOTION_SCRIPT_SEED_DIR

FILE_NAME = re.compile(r"[\w.-]+\.json", re.ASCII)
BAD_FILES_ARG = "--files에는 seed-data/emotion-scripts 안의 JSON 파일명만 지정할 수 있습니다."
MISSING_DATABASE_URL = "DATABASE_URL이 없습니다. 저장소 루트 .env를 확인하세요."


class ScriptSeedError(ValueError):
    pass


def select_seed_files(seed_dir: Path, files_arg: str | None) -> list[str]:
    if files_arg:
        files = [name.strip() for name in files_arg.split(",") if name.strip()]
    else:
        files = sorted(path.name for path in seed_dir.iterdir() if path.name.endswith(".json"))
    if any(FILE_NAME.fullmatch(name) is None for name in files):
        raise ScriptSeedError(BAD_FILES_ARG)
    return files


def validate_script_seed(config: Any, *, file: str = "seed") -> dict[str, Any]:
    """Shape + every line through the admin rules. Raises :class:`ScriptSeedError`."""

    if not isinstance(config, dict):
        raise ScriptSeedError(f"{file}: seed 는 JSON 객체여야 합니다.")
    if config.get("version") != 1:
        raise ScriptSeedError(f"{file}: emotion script seed version은 1이어야 합니다.")
    try:
        language = validate_language(config.get("language"))
    except Exception as error:  # noqa: BLE001 - ApiError → command error
        raise ScriptSeedError(f"{file}: {error}") from None
    emotions = config.get("emotions")
    if not isinstance(emotions, dict):
        raise ScriptSeedError(f"{file}: emotions 는 객체여야 합니다.")
    missing = [emotion for emotion in EMOTION_IDS if not emotions.get(emotion)]
    if missing:
        raise ScriptSeedError(f"{file}: 감정 대본이 비어 있습니다: {', '.join(missing)}")
    unknown = [emotion for emotion in emotions if emotion not in EMOTION_IDS]
    if unknown:
        raise ScriptSeedError(f"{file}: 알 수 없는 감정: {', '.join(unknown)}")
    validation = config.get("validation")
    if not isinstance(validation, list) or not validation:
        raise ScriptSeedError(f"{file}: validation 은 비어 있지 않은 배열이어야 합니다.")
    design = config.get("design") or []
    if not isinstance(design, list):
        raise ScriptSeedError(f"{file}: design 은 배열이어야 합니다.")
    for kind, emotion, texts in (
        ("validation", None, validation),
        ("design", None, design),
        *(("emotion", emotion, texts) for emotion, texts in emotions.items()),
    ):
        if not isinstance(texts, list):
            raise ScriptSeedError(f"{file}: {emotion or 'validation'} 은 배열이어야 합니다.")
        seen: set[str] = set()
        for index, text in enumerate(texts):
            where = f"{file}:{emotion or 'validation'}[{index}]"
            try:
                checked = validate_script_line(text, kind=kind, language=language)
            except Exception as error:  # noqa: BLE001 - ApiError → command error
                raise ScriptSeedError(f"{where}: {error}") from None
            if checked["text"] != text:
                raise ScriptSeedError(f"{where}: 앞뒤 공백을 지우세요.")
            if text in seen:
                raise ScriptSeedError(f"{where}: 같은 줄이 두 번 있습니다.")
            seen.add(text)
    config["language"] = language
    return config


def load_bundles(seed_dir: Path, files: Sequence[str]) -> list[ScriptSeedBundle]:
    bundles = []
    languages: dict[str, str] = {}
    for name in files:
        config = validate_script_seed(
            json.loads((seed_dir / name).read_text(encoding="utf-8")), file=name
        )
        if config["language"] in languages:
            raise ScriptSeedError(
                f"{name}: 언어 {config['language']} 가 {languages[config['language']]} 와 겹칩니다."
            )
        languages[config["language"]] = name
        bundles.append(ScriptSeedBundle(file=name, config=config))
    return bundles


def print_plan(bundles: Sequence[ScriptSeedBundle], *, dry_run: bool, out: TextIO) -> None:
    heading = "검증 완료 (dry-run — 아무것도 쓰지 않는다)" if dry_run else "적재 시작"
    print(f"\n감정 대본 Seed {heading}\n", file=out)
    for bundle in bundles:
        config = bundle.config
        lines = seed_lines(config)
        emotion_count = sum(1 for line in lines if line["kind"] == "emotion")
        tagged = sum(
            1 for line in lines if line["kind"] == "emotion" and line["text"].startswith("[")
        )
        print(
            f"  언어 {config['language']} ({bundle.file}) — 감정 줄 {emotion_count}"
            f"(태그 {tagged}) · 검증 줄 {len(config['validation'])}"
            f" · 디자인 줄 {len(config.get('design') or [])}",
            file=out,
        )
    print("  외부 API 호출 0\n", file=out)


def print_results(results: Sequence[dict[str, Any]], *, out: TextIO) -> None:
    for result in results:
        print(
            f"  {result['language']} ({result['file']}): 삽입 {result['inserted']} · "
            f"검증 {result['verified']}",
            file=out,
        )
    print("\n완료. 확인: GET /api/v1/emotion-scripts?language=<언어>\n", file=out)


def default_seed_dir() -> Path:
    return EMOTION_SCRIPT_SEED_DIR


async def load_seed(database_url: str, bundles: Sequence[ScriptSeedBundle]) -> list[dict[str, Any]]:
    from app.db.emotion_script_seeds import seed_emotion_script_bundles
    from app.db.session import Database

    database = Database.from_url(database_url, pool_size=1)
    try:
        return await seed_emotion_script_bundles(database, bundles)
    finally:
        await database.dispose()

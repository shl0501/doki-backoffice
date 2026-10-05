"""Dry-run plan parity: the CLI must print what ``run-pipeline.mjs --dry-run`` printed.

The goldens in ``tests/fixtures/parity/dry-run/`` are the exact stdout bytes of the JS at commit
3721603 (see ``index.json`` for the argv and ``../README.md`` for the capture rules). The only
translation this test applies is the one intentional flag change: the JS took a config *path*,
the Python CLI takes the config *set name* resolved through the resources allowlist.

One line of four goldens is no longer the JS bytes (2026-10, MIGRATION.md): the shipped sets
moved to the literature emotion gate, so the Stage 3 line quotes the pool + control reference
(~300 TTS) and 20 instead of 70 per-sentence neutral references. ``pipeline-smoke.txt`` (no
gate) is still the untouched JS output.

The entry point is the real ``app.cli.main``; no network, no files written (the ``--dry-run``
branch returns before any key check, any state file and any port).
"""

import json
import re
from pathlib import Path

import pytest

from app import cli

DRY_RUN_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "parity" / "dry-run"
CONFIG_FLAG = re.compile(r"--config=.*pipeline-config\.([A-Za-z0-9_-]+)\.json\Z")


def _entries() -> list[dict]:
    return json.loads((DRY_RUN_DIR / "index.json").read_text(encoding="utf-8"))["runs"]


def _pipeline_argv(entry: dict) -> list[str]:
    """``node voice-lab/run-pipeline.mjs --flags…`` -> ``pipeline --flags…`` with a set name."""

    argv = ["pipeline"]
    for arg in entry["argv"][2:]:
        match = CONFIG_FLAG.fullmatch(arg)
        argv.append(f"--config={match.group(1)}" if match else arg)
    return argv


def test_index_lists_every_golden_file() -> None:
    listed = {entry["stdout_file"] for entry in _entries()}
    on_disk = {path.name for path in DRY_RUN_DIR.glob("*.txt")}
    assert listed == on_disk


@pytest.mark.parametrize("entry", _entries(), ids=lambda entry: entry["name"])
def test_dry_run_plan_matches_the_js_golden(
    entry: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = cli.main(_pipeline_argv(entry))
    captured = capsys.readouterr()

    golden = (DRY_RUN_DIR / entry["stdout_file"]).read_text(encoding="utf-8")
    assert captured.out.replace("\r\n", "\n") == golden
    assert captured.err.replace("\r\n", "\n") == entry["stderr"]
    assert exit_code == entry["exit_code"]

#!/usr/bin/env bash
set -euo pipefail

service_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$service_root"

python_bin="${EVAL_PYTHON:-$service_root/.venv/bin/python}"
ruff_bin="${EVAL_RUFF:-$service_root/.venv/bin/ruff}"
pytest_bin="${EVAL_PYTEST:-$service_root/.venv/bin/pytest}"

"$ruff_bin" check src tests
"$pytest_bin" -q

build_dir="$(mktemp -d)"
install_dir="$(mktemp -d)"
trap 'rm -rf "$build_dir" "$install_dir"' EXIT

mkdir -p "$build_dir/source"
cp pyproject.toml README.md "$build_dir/source/"
cp -R src "$build_dir/source/src"
"$python_bin" -m build "$build_dir/source" --wheel --no-isolation --outdir "$build_dir"
wheel_path="$(find "$build_dir" -maxdepth 1 -name '*.whl' -print -quit)"

"$python_bin" - "$wheel_path" <<'PY'
from pathlib import Path
import sys
from zipfile import ZipFile

wheel = Path(sys.argv[1])
with ZipFile(wheel) as archive:
    names = archive.namelist()
    assert not any("relationship_quest_chat" in name for name in names)
    assert not any("/archive/" in name or name.startswith("archive/") for name in names)
    evaluators = [name for name in names if "/resources/evaluators/" in name]
    assert len(evaluators) == 2, evaluators
PY

"$python_bin" -m venv "$install_dir/venv"
"$install_dir/venv/bin/pip" install "$wheel_path"
(
    cd "$install_dir"
    "$install_dir/venv/bin/python" - <<'PY'
from relationship_quest_eval.judge_evaluators import load_judge_evaluators
from importlib.util import find_spec

assert find_spec("relationship_quest_chat") is None
assert len(load_judge_evaluators()) == 2
PY
    "$install_dir/venv/bin/relationship-quest-eval" --help >/dev/null
)

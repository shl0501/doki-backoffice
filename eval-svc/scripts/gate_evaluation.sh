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
    examples = {
        name.rsplit("/", 1)[-1]
        for name in names
        if "/resources/examples/" in name
    }
    required_examples = {
        "synthetic-calibration-items-v1.json",
        "synthetic-calibration-policy-v1.json",
        "synthetic-calibration-result-v1.json",
        "synthetic-empty-records-v1.json",
        "synthetic-report-policy-v1.json",
        "synthetic-report-records-v1.json",
        "synthetic-report-result-v1.json",
        "synthetic-score-delivery-config-v1.json",
        "synthetic-score-item-v1.json",
        "synthetic-score-judgment-v1.json",
        "synthetic-turn-item-v1.json",
        "synthetic-turn-judge-spec-v1.json",
    }
    assert examples == required_examples, (examples, required_examples)
PY

"$python_bin" -m venv "$install_dir/venv"
"$install_dir/venv/bin/pip" install "$wheel_path"

mkdir -p "$install_dir/home" "$install_dir/tmp" "$install_dir/workspace"
(
    cd "$install_dir/workspace"
    minimal_env=(
        env -i
        "PATH=$install_dir/venv/bin:/usr/bin:/bin"
        "HOME=$install_dir/home"
        "TMPDIR=$install_dir/tmp"
        "PYTHONNOUSERSITE=1"
    )
    "${minimal_env[@]}" python - <<'PY'
from relationship_quest_eval.judge_evaluators import load_judge_evaluators
from importlib.util import find_spec

assert find_spec("relationship_quest_chat") is None
assert len(load_judge_evaluators()) == 2
PY
    example_root="$(
        "${minimal_env[@]}" python -c \
            'from importlib.resources import files; print(files("relationship_quest_eval").joinpath("resources/examples"))'
    )"
    cli=("${minimal_env[@]}" relationship-quest-eval)

    "${cli[@]}" turn-validate \
        --item "$example_root/synthetic-turn-item-v1.json" \
        --judge-spec "$example_root/synthetic-turn-judge-spec-v1.json" \
        >turn-validation.json
    "${cli[@]}" turn-evaluate \
        --item "$example_root/synthetic-turn-item-v1.json" \
        --judge-spec "$example_root/synthetic-turn-judge-spec-v1.json" \
        --output-dir model-plan \
        >model-plan.json
    "${cli[@]}" turn-report \
        --records "$example_root/synthetic-report-records-v1.json" \
        --policy "$example_root/synthetic-report-policy-v1.json" \
        --output report-artifact.json \
        >report-command.json
    "${cli[@]}" judge-calibrate \
        --frozen-items "$example_root/synthetic-calibration-items-v1.json" \
        --human-records "$example_root/synthetic-empty-records-v1.json" \
        --judge-records "$example_root/synthetic-empty-records-v1.json" \
        --policy "$example_root/synthetic-calibration-policy-v1.json" \
        --output calibration-artifact.json \
        >calibration-command.json
    "${cli[@]}" turn-publish-score \
        --item "$example_root/synthetic-score-item-v1.json" \
        --judgment "$example_root/synthetic-score-judgment-v1.json" \
        --judge-spec "$example_root/synthetic-turn-judge-spec-v1.json" \
        --delivery-config "$example_root/synthetic-score-delivery-config-v1.json" \
        --output-dir score-plan \
        >score-plan.json

    set +e
    "${cli[@]}" turn-evaluate \
        --item "$example_root/synthetic-turn-item-v1.json" \
        --judge-spec "$example_root/synthetic-turn-judge-spec-v1.json" \
        --output-dir missing-config-attempt \
        --execute \
        --execution-config "$install_dir/workspace/absent-model-config.json" \
        --attempt-id must-not-run \
        --recorded-at 2026-09-09T12:00:00Z \
        >missing-config-result.json
    missing_config_status=$?
    set -e
    test "$missing_config_status" -eq 2

    "${minimal_env[@]}" python - \
        report-artifact.json \
        "$example_root/synthetic-report-result-v1.json" \
        calibration-artifact.json \
        "$example_root/synthetic-calibration-result-v1.json" \
        model-plan/evaluation-plan.json \
        score-plan/score-delivery-plan.json \
        missing-config-result.json <<'PY'
import json
from pathlib import Path
import sys

def load(index: int):
    return json.loads(Path(sys.argv[index]).read_text(encoding="utf-8"))

report_artifact = load(1)
expected_report = load(2)
calibration_artifact = load(3)
expected_calibration = load(4)
model_plan = load(5)
score_plan = load(6)
missing_config = load(7)

assert report_artifact["result"]["content"] == expected_report
assert calibration_artifact["result"]["content"] == expected_calibration
scope = expected_report["scopes"][0]
assert scope["counts"] == {
    "frozenItems": 10,
    "eligible": 10,
    "acceptabilityResolved": 8,
    "bad": 2,
    "acceptable": 6,
    "acceptabilityUnresolved": 2,
    "gradeResolved": 6,
    "gradeUnresolvedAcceptable": 2,
    "pending": 2,
    "error": 0,
    "abstain": 0,
    "notApplicable": 0,
}
assert scope["metrics"]["observedBadRate"] == 0.25
assert scope["metrics"]["missingLabelSensitivity"] == [0.2, 0.4]
assert expected_report["calibrationStatus"] == "NOT_VALIDATED"
assert expected_report["qualityDecision"] == "HOLD"
assert expected_calibration["trustedHumanRecordCount"] == 0
assert model_plan["executionAuthorized"] is False
assert model_plan["remoteAccessAttempted"] is False
assert score_plan["executionAuthorized"] is False
assert score_plan["remoteAccessAttempted"] is False
assert missing_config["runStatus"] == "INVALID"
assert "configuration file not found" in missing_config["error"]
PY
)

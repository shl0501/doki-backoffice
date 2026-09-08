#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 || -z "$1" ]]; then
    echo "usage: $0 IMAGE" >&2
    exit 2
fi

image="$1"
service_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
input_root="$service_root/src/relationship_quest_eval/resources/examples"

docker run --rm \
    --network none \
    --user 65532:65532 \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m,mode=1777 \
    --mount "type=bind,src=$input_root,dst=/inputs,readonly" \
    --mount type=tmpfs,destination=/output,tmpfs-mode=1777 \
    --entrypoint /bin/sh \
    "$image" \
    -eu -c '
        mkdir /tmp/foreign-cwd
        cd /tmp/foreign-cwd
        relationship-quest-eval turn-validate \
            --item /inputs/synthetic-turn-item-v1.json \
            --judge-spec /inputs/synthetic-turn-judge-spec-v1.json \
            >/output/turn-validation.json
        relationship-quest-eval turn-evaluate \
            --item /inputs/synthetic-turn-item-v1.json \
            --judge-spec /inputs/synthetic-turn-judge-spec-v1.json \
            --output-dir /output/model-plan \
            >/output/model-plan-command.json
        relationship-quest-eval turn-report \
            --records /inputs/synthetic-report-records-v1.json \
            --policy /inputs/synthetic-report-policy-v1.json \
            --output /output/report-artifact.json \
            >/output/report-command.json
        relationship-quest-eval judge-calibrate \
            --frozen-items /inputs/synthetic-calibration-items-v1.json \
            --human-records /inputs/synthetic-empty-records-v1.json \
            --judge-records /inputs/synthetic-empty-records-v1.json \
            --policy /inputs/synthetic-calibration-policy-v1.json \
            --output /output/calibration-artifact.json \
            >/output/calibration-command.json
        relationship-quest-eval turn-publish-score \
            --item /inputs/synthetic-score-item-v1.json \
            --judgment /inputs/synthetic-score-judgment-v1.json \
            --judge-spec /inputs/synthetic-turn-judge-spec-v1.json \
            --delivery-config /inputs/synthetic-score-delivery-config-v1.json \
            --output-dir /output/score-plan \
            >/output/score-plan-command.json
        if relationship-quest-eval turn-evaluate \
            --item /inputs/synthetic-turn-item-v1.json \
            --judge-spec /inputs/synthetic-turn-judge-spec-v1.json \
            --output-dir /output/missing-config-attempt \
            --execute \
            --execution-config /inputs/absent-model-config.json \
            --attempt-id must-not-run \
            --recorded-at 2026-09-09T12:00:00Z \
            >/output/missing-config-result.json; then
            exit 1
        else
            test "$?" -eq 2
        fi
        python - /output/report-artifact.json \
            /inputs/synthetic-report-result-v1.json \
            /output/calibration-artifact.json \
            /inputs/synthetic-calibration-result-v1.json \
            /output/model-plan/evaluation-plan.json \
            /output/score-plan/score-delivery-plan.json \
            /output/missing-config-result.json <<'"'"'PY'"'"'
import json
from pathlib import Path
import sys

def load(index):
    return json.loads(Path(sys.argv[index]).read_text(encoding="utf-8"))

report = load(1)["result"]["content"]
expected_report = load(2)
calibration = load(3)["result"]["content"]
expected_calibration = load(4)
model_plan = load(5)
score_plan = load(6)
missing_config = load(7)

assert report == expected_report
assert calibration == expected_calibration
scope = report["scopes"][0]
assert scope["counts"]["eligible"] == 10
assert scope["counts"]["acceptabilityResolved"] == 8
assert scope["counts"]["bad"] == 2
assert scope["counts"]["acceptabilityUnresolved"] == 2
assert scope["counts"]["gradeResolved"] == 6
assert scope["counts"]["gradeUnresolvedAcceptable"] == 2
assert scope["counts"]["pending"] == 2
assert scope["metrics"]["observedBadRate"] == 0.25
assert scope["metrics"]["missingLabelSensitivity"] == [0.2, 0.4]
assert report["calibrationStatus"] == "NOT_VALIDATED"
assert report["qualityDecision"] == "HOLD"
assert calibration["trustedHumanRecordCount"] == 0
assert model_plan["remoteAccessAttempted"] is False
assert score_plan["remoteAccessAttempted"] is False
assert missing_config["runStatus"] == "INVALID"
assert "configuration file not found" in missing_config["error"]
PY
    '

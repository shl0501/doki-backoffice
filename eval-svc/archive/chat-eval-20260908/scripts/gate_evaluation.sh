#!/usr/bin/env bash
# Evaluation lane: harness tests + network-free dataset validations.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run pytest -q packages/relationship-quest-eval/tests
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 >/dev/null
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.7.0 >/dev/null
uv run relationship-quest-eval validate-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0 >/dev/null
echo "evaluation lane: OK"

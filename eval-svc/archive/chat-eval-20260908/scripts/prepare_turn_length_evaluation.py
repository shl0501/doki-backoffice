"""Freeze a paired output-contract experiment using the existing one-call runner."""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import evaluate_turn_economy as base  # noqa: E402

NEW_LENGTH = (
    "한 턴은 대개 짧은 1~2문장으로 끝낸다. 자기 이야기나 설명이 필요한 경우 3문장, "
    "꼭 필요한 말이 남았을 때만 4문장까지 쓴다. 문장 수를 채우려고 말을 보태지 않는다."
)
REPLACEMENTS = {
    "보통 2~3문장으로 답하고, 꼭 필요한 말이 남았을 때만 네 번째 문장을 쓴다. "
    "한마디로 충분하면 한마디로 끝낸다.": NEW_LENGTH,
    "한 턴은 보통 2~3문장으로 쓰고, 꼭 필요한 말이 남을 때만 4문장까지 쓴다.": NEW_LENGTH,
}


def replace_length(messages):
    result = [dict(m) for m in messages]
    for old, new in REPLACEMENTS.items():
        if sum(m["content"].count(old) for m in result if m["role"] == "system") != 1:
            raise ValueError("each output-length contract must occur exactly once in SYSTEM")
        for message in result:
            if message["role"] == "system":
                message["content"] = message["content"].replace(old, new)
    return result


def prepare(root: Path, output: Path):
    if output.exists():
        raise FileExistsError(output)
    requests = []
    for case in base.build_cases(root):
        for arm in ("baseline", "candidate"):
            messages = case["messages"] if arm == "baseline" else replace_length(case["messages"])
            row = dict(case, arm=arm, messages=messages)
            row.pop("characterVoice")
            row["requestHash"] = base.digest(messages)
            requests.append(row)
    random.Random(20260907).shuffle(requests)
    assert len(requests) == sum(base.MAX_CALLS.values())
    plan = {
        "schemaVersion": "turn-economy-evaluation-v1",
        "baselineFrame": base.BASE_FRAME,
        "candidateFields": ["writer.dialogueOutputContract", "bundle.dialogue.contract.length"],
        "currentResponsePriorityChanged": False,
        "replacementsHash": base.digest(REPLACEMENTS),
        "requestsHash": base.digest(requests),
        "runnerHash": base.digest(Path(base.__file__).read_text()),
        "preparerHash": base.digest(Path(__file__).read_text()),
        "maximumActorCalls": len(requests),
        "splitCalls": base.MAX_CALLS,
        "seed": 20260907,
        "model": base.MODEL,
        "retries": 0,
        "maxOutputTokens": 600,
        "outputPostprocessing": False,
        "runtimeDatabase": False,
        "tts": False,
        "humanLabels": 0,
        "judgeCalls": 0,
        "scope": "30 DEV contexts and the same 40 previously unexecuted confirmation contexts",
    }
    output.mkdir(parents=True)
    for name, value in (("plan", plan), ("requests", requests), ("replacements", REPLACEMENTS)):
        base.write_json(output / f"{name}.json", value)
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(ROOT, args.output), ensure_ascii=False, indent=2))

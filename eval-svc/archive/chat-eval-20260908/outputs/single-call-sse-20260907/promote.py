"""Pin the reviewed speech-act prompt through the immutable content bump API."""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
from pathlib import Path

from relationship_quest_chat.content_cli.bump import apply_bump, plan_bump

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = ROOT / "data"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    frame = json.loads((HERE / "candidate-frame-v26.json").read_text())
    delta = json.loads((HERE / "candidate-deltas.json").read_text())
    raw = json.dumps(frame, ensure_ascii=False, indent=2) + "\n"
    target = DATA / "prompt_frames/split-frame-r5-v26.json"
    if target.exists():
        assert target.read_text() == raw, "immutable frame collision"
    else:
        target.write_text(raw)
    plan = plan_bump(DATA, frame="split-frame-r5-v26", keep_prompt_versions=True)
    writes = []
    for write in plan.writes:
        payload = copy.deepcopy(write.payload)
        if write.kind == "split_prompt_bundle":
            contract = payload["dialogue"]["contract"]
            assert contract.count(delta["oldLengthSentence"]) == 1
            payload["dialogue"]["contract"] = contract.replace(
                delta["oldLengthSentence"], delta["newLengthSentence"]
            )
            if "turnBlock" in payload["dialogue"]:
                turn = payload["dialogue"]["turnBlock"]
                assert turn.count(delta["oldTopicSentence"]) == 1
                payload["dialogue"]["turnBlock"] = turn.replace(
                    delta["oldTopicSentence"], delta["newTopicSentence"]
                )
        writes.append(dataclasses.replace(write, payload=payload))
    plan = dataclasses.replace(plan, writes=tuple(writes))
    recorded = json.loads(json.dumps(dataclasses.asdict(plan), default=str))
    path = HERE / "content-plan.json"
    if args.apply:
        assert json.loads(path.read_text()) == recorded
        apply_bump(plan, DATA)
        print("Applied", len(plan.writes), "dependent revisions")
    else:
        path.write_text(json.dumps(recorded, ensure_ascii=False, indent=2) + "\n")
        print("Planned", len(plan.writes), "dependent revisions")


if __name__ == "__main__":
    main()

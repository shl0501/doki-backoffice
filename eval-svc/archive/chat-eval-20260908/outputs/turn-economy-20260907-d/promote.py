"""Promote the measured length contract through immutable content revisions."""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from relationship_quest_chat.content_cli.bump import apply_bump, plan_bump  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    changes = json.loads((HERE / "replacements.json").read_text())
    old_output, old_bundle = changes
    data = ROOT / "data"
    frame = json.loads((data / "prompt_frames/split-frame-r5-v26.json").read_text())
    frame["promptFrameRevision"] = "split-frame-r5-v27"
    assert frame["writer"]["dialogueOutputContract"].count(old_output) == 1
    frame["writer"]["dialogueOutputContract"] = frame["writer"]["dialogueOutputContract"].replace(
        old_output, changes[old_output]
    )
    target = data / "prompt_frames/split-frame-r5-v27.json"
    raw = json.dumps(frame, ensure_ascii=False, indent=2) + "\n"
    if target.exists():
        assert target.read_text() == raw, "immutable frame collision"
    else:
        with target.open("x") as stream:
            stream.write(raw)
    plan = plan_bump(data, frame="split-frame-r5-v27")
    writes = []
    for write in plan.writes:
        payload = copy.deepcopy(write.payload)
        if write.kind == "split_prompt_bundle":
            contract = payload["dialogue"]["contract"]
            assert contract.count(old_bundle) == 1
            payload["dialogue"]["contract"] = contract.replace(old_bundle, changes[old_bundle])
        writes.append(dataclasses.replace(write, payload=payload))
    plan = dataclasses.replace(plan, writes=tuple(writes))
    record = json.loads(json.dumps(dataclasses.asdict(plan), default=str))
    plan_path = HERE / "content-plan.json"
    if args.apply:
        assert json.loads(plan_path.read_text()) == record, "plan changed since review"
        apply_bump(plan, data)
        print("Applied", len(plan.writes), "dependent revisions")
    else:
        with plan_path.open("x") as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        print("Planned", len(plan.writes), "dependent revisions with new prompt versions")


if __name__ == "__main__":
    main()

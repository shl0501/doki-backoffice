from __future__ import annotations

import json

from support import compile_fixture

from relationship_quest_eval.paths import eval_package_root


def test_core_dating_v1_wire_matches_reviewable_golden_fixture() -> None:
    compiled = compile_fixture()
    actual = {
        "bundleVersion": compiled.bundle_version,
        "componentHashes": compiled.component_hash_map(),
        "fullPromptHash": compiled.full_prompt_hash,
        "messages": [message.as_dict() for message in compiled.messages],
    }
    golden = json.loads(
        (
            eval_package_root() / "tests" / "fixtures" / "prompt_golden" / "core-dating-v1.json"
        ).read_text()
    )

    assert actual == golden

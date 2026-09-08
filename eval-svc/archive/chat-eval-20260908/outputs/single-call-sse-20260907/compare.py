"""Paired single-call comparison on frozen real histories; no output edits or DB."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import lzma
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.prompting.frame import render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.spoken_dialogue import count_spoken_sentences
from relationship_quest_chat.ports.author import TextAuthorRequest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONFIG = "dialogue-gemini-3-6-flash-native-minimal-v1"


def read(path):
    raw = path.read_text() if path.exists() else lzma.open(str(path) + ".xz", "rt").read()
    return (
        [json.loads(line) for line in raw.splitlines()]
        if path.suffix == ".jsonl"
        else json.loads(raw)
    )


def source_cases():
    result = []
    for label, path in [
        ("long-history", ROOT / "outputs/journey-live-20260906/provider-calls.json"),
        (
            "recent-history",
            ROOT / "outputs/utterance-contract-20260907/journey/provider-calls.json",
        ),
    ]:
        calls = [
            call
            for call in read(path)
            if call["role"] == "dialogue" and call["method"] == "complete_text_stream"
        ]
        # Freeze ten evenly spaced actual turns, including late history/free chat.
        indices = [round(i * (len(calls) - 1) / 9) for i in range(10)]
        for index in indices:
            call = calls[index]
            result.append(
                {"id": f"{label}.{call['call']}", "messages": call["request"]["messages"]}
            )
    for row in read(ROOT / "outputs/utterance-contract-20260907/final65/requests.jsonl"):
        if row["caseId"].endswith(("-ch3.banter", "-ch1.unprovoked", "-ch1.apology")):
            result.append({"id": row["caseId"], "messages": row["messages"]})
    return result


def request_for(case, variant, old, candidate, deltas):
    messages = json.loads(json.dumps(case["messages"]))
    if variant == "speech-act":
        changes = [
            (old["spokenRegisterNorm"], candidate["spokenRegisterNorm"]),
            (
                render_field(
                    old["dialogueOutputContract"], schema_version="character-dialogue-text-v1"
                ),
                render_field(
                    candidate["dialogueOutputContract"], schema_version="character-dialogue-text-v1"
                ),
            ),
            (deltas["oldLengthSentence"], deltas["newLengthSentence"]),
            (deltas["oldTopicSentence"], deltas["newTopicSentence"]),
        ]
        for before, after in changes:
            hits = sum(m["content"].count(before) for m in messages if m["role"] == "system")
            assert hits == 1, (case["id"], before[:80], hits)
            for message in messages:
                if message["role"] == "system":
                    message["content"] = message["content"].replace(before, after)
        assert [m for m in messages if m["role"] != "system"] == [
            m for m in case["messages"] if m["role"] != "system"
        ]
    return TextAuthorRequest(
        messages=tuple(ChatMessage(ChatRole(m["role"]), m["content"]) for m in messages),
        model_config_version=CONFIG,
        operation_name="evaluate-single-call-speech-act",
        metadata=(("caseId", case["id"]), ("variant", variant)),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    old = read(ROOT / "data/prompt_frames/split-frame-r5-v25.json")["writer"]
    candidate = read(HERE / "candidate-frame-v26.json")["writer"]
    deltas = read(HERE / "candidate-deltas.json")
    requests = [
        {
            "id": case["id"],
            "variant": variant,
            "request": request_for(case, variant, old, candidate, deltas),
        }
        for case in source_cases()
        for variant in ("baseline", "speech-act")
    ]
    wire = [dict(row, request=dataclasses.asdict(row["request"])) for row in requests]
    raw = json.dumps(wire, ensure_ascii=False, indent=2) + "\n"
    plan = {
        "cases": len(requests) // 2,
        "providerCalls": len(requests),
        "maxProviderCalls": len(requests),
        "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
        "model": CONFIG,
        "allActualHistoryUnchanged": True,
        "postProcessing": False,
        "tracing": False,
        "database": False,
        "concurrency": 3,
    }
    if not args.execute:
        (HERE / "paired-requests.json").write_text(raw)
        (HERE / "paired-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(json.dumps(plan))
        return
    assert len(requests) <= 70
    assert (HERE / "paired-requests.json").read_text() == raw
    assert read(HERE / "paired-plan.json") == plan
    cfg = LocalModelConfigRegistry(ROOT / "data/models").resolve(CONFIG)
    assert cfg.reasoning_effort == "minimal" and cfg.max_retries == 0
    assert cfg.max_output_tokens == 600 and cfg.model == "gemini-3.6-flash"
    key = dotenv_values(args.env_file)[cfg.api_key_env]

    def execute(row):
        client = GeminiNativeTextAuthorClient(config=cfg, api_key=key)
        try:
            completion = client.complete_text_stream(row["request"])
            return {
                "id": row["id"],
                "variant": row["variant"],
                "text": completion.text,
                "sentences": count_spoken_sentences(completion.text),
                "characters": len(completion.text),
                "completion": dataclasses.asdict(completion),
            }
        except Exception as exc:
            return {"id": row["id"], "variant": row["variant"], "errorType": type(exc).__name__}

    with (HERE / "paired-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for future in as_completed([pool.submit(execute, row) for row in requests]):
            result = future.result()
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            out.flush()
            print(
                result["id"],
                result["variant"],
                result.get("text", result.get("errorType")),
                flush=True,
            )


if __name__ == "__main__":
    main()

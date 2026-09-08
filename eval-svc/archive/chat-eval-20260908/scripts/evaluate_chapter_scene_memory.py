"""Offline-first, bounded scene-memory comparison; never touches application sessions.

prepare freezes 6 synthetic cases x 3 arms x 2 samples (36 actor calls).
run executes a prepared experiment once. No retries, repairs, TTS, DB or tracing.
Outputs require semantic review; a word match is not a correctness verdict.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from uuid import UUID

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_persona_v5,
    resolve_quest,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.ports.author import TextAuthorRequest

ROOT = Path(__file__).resolve().parents[1]
CHARACTER_UID = UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae")
CHAPTER_UID = UUID("63d777c8-a83c-430f-b58b-8dd2911e3c4a")
BASE_QUEST = "park-sera-quest-v26"
CANDIDATE_QUEST = "park-sera-quest-v29"
BASE_CHAPTER = "park-sera-date-hotel-lounge-v22"
CANDIDATE_CHAPTER = "park-sera-date-hotel-lounge-v25"
BASE_BUNDLE = "park-sera-date-hotel-lounge-r17"
CANDIDATE_BUNDLE = "park-sera-date-hotel-lounge-r18"
BASE_FRAME = "split-frame-r5-v27"
CANDIDATE_FRAME = "split-frame-r5-v28"
RULES_ONLY_FRAME = "split-frame-r5-v28-rules-only-eval"
ARM_ORDER = {
    1: ("baseline", "rules_only", "candidate"),
    2: ("candidate", "rules_only", "baseline"),
}
MODEL = "dialogue-gemini-3-6-flash-native-minimal-v1"
MAX_CALLS = 36
CORPUS = Path("data/evaluation/chapter-scene-memory-v1/cases.json")


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def messages(rows: list[dict]) -> tuple[ChatMessage, ...]:
    return tuple(ChatMessage(ChatRole(row["role"]), row["content"]) for row in rows)


def _normalized_bundle(candidate, baseline):
    assessment = candidate.assessment
    baseline_assessment = baseline.assessment
    if assessment is not None and baseline_assessment is not None:
        candidate_tail = assessment.contract.split("\n", 1)[1]
        baseline_tail = baseline_assessment.contract.split("\n", 1)[1]
        if candidate_tail != baseline_tail:
            raise ValueError("candidate assessor contract changed beyond its version header")
        assessment = dataclasses.replace(
            assessment,
            prompt_version=baseline_assessment.prompt_version,
            contract=baseline_assessment.contract,
        )
    final_dialogue = candidate.final_dialogue
    if final_dialogue is not None and baseline.final_dialogue is not None:
        final_dialogue = dataclasses.replace(
            final_dialogue,
            prompt_version=baseline.final_dialogue.prompt_version,
        )
    return dataclasses.replace(
        candidate,
        revision=baseline.revision,
        source_digest=baseline.source_digest,
        frame_revision=baseline.frame_revision,
        dialogue=dataclasses.replace(
            candidate.dialogue,
            prompt_version=baseline.dialogue.prompt_version,
        ),
        assessment=assessment,
        final_dialogue=final_dialogue,
    )


def _assert_comparable_content(
    baseline,
    candidate,
    baseline_persona,
    candidate_persona,
    baseline_profile,
    candidate_profile,
) -> None:
    if baseline.definition.chapter_revision != BASE_CHAPTER:
        raise ValueError(f"baseline must pin {BASE_CHAPTER}")
    if candidate.definition.chapter_revision != CANDIDATE_CHAPTER:
        raise ValueError(f"candidate must pin {CANDIDATE_CHAPTER}")
    if baseline.prompt_bundle.revision != BASE_BUNDLE:
        raise ValueError(f"baseline must pin {BASE_BUNDLE}")
    if candidate.prompt_bundle.revision != CANDIDATE_BUNDLE:
        raise ValueError(f"candidate must pin {CANDIDATE_BUNDLE}")
    if baseline.prompt_frame.revision != BASE_FRAME:
        raise ValueError(f"baseline must pin {BASE_FRAME}")
    if candidate.prompt_frame.revision != CANDIDATE_FRAME:
        raise ValueError(f"candidate must pin {CANDIDATE_FRAME}")
    baseline_definition = baseline.definition
    candidate_definition = candidate.definition
    # 오프닝 **음성 id** 는 이 비교에서 정규화한다 — 아래 compile 이 쓰는 것은 opening.text 뿐이고,
    # 소리를 다시 만들면(voice-svc 재발행) 객체가 새 키라 id 가 새로 난다. 그 차이로 A/B 를 멈추면
    # 프롬프트와 무관한 이유로 평가가 죽는다. **문장이 바뀌면 여전히 걸린다.**
    if candidate_definition.opening is not None and baseline_definition.opening is not None:
        candidate_definition = dataclasses.replace(
            candidate_definition,
            opening=dataclasses.replace(
                candidate_definition.opening,
                opening_asset_id=baseline_definition.opening.opening_asset_id,
            ),
        )
    normalized_definition = dataclasses.replace(
        candidate_definition,
        chapter_revision=baseline_definition.chapter_revision,
        split_prompt_bundle_revision=baseline_definition.split_prompt_bundle_revision,
        source_digest=baseline_definition.source_digest,
    )
    checks = {
        "persona": candidate_persona == baseline_persona,
        "relationship profile": candidate_profile == baseline_profile,
        "chapter definition": normalized_definition == baseline_definition,
        "chapter contract": candidate.contract == baseline.contract,
        "chapter assets": candidate.assets == baseline.assets,
        "prompt bundle": _normalized_bundle(candidate.prompt_bundle, baseline.prompt_bundle)
        == baseline.prompt_bundle,
    }
    changed = [name for name, same in checks.items() if not same]
    if changed:
        raise ValueError("candidate changed non-frame content: " + ", ".join(changed))


def prepare(root: Path, output: Path) -> dict:
    if output.exists():
        raise FileExistsError(output)
    corpus = json.loads((root / CORPUS).read_text())
    if len(corpus["cases"]) != 6 or len({case["id"] for case in corpus["cases"]}) != 6:
        raise ValueError("comparison requires exactly six distinct cases")
    archives = tuple(
        ChapterDialogueArchive(
            schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            run_id=archive["runId"],
            chapter_uid=UUID(archive["chapterUid"]),
            resulting_stage=Stage(archive["resultingStage"]),
            messages=messages(archive["messages"]),
        )
        for archive in corpus["archives"]
    )
    source = FileContentSource(root / "data")
    registry = LocalModelConfigRegistry(root / "data/models")
    active_candidate = quest_for_character_uid(source, CHARACTER_UID)
    if active_candidate.quest_revision != CANDIDATE_QUEST:
        raise ValueError(f"active candidate quest must be {CANDIDATE_QUEST}")
    baseline_quest = resolve_quest(source, BASE_QUEST)
    candidate_quest = resolve_quest(source, CANDIDATE_QUEST)
    if active_candidate != candidate_quest:
        raise ValueError("active candidate quest differs from its immutable revision")
    baseline_content = resolve_quest_chapter(source, baseline_quest, CHAPTER_UID)
    candidate_content = resolve_quest_chapter(source, candidate_quest, CHAPTER_UID)
    baseline_persona = resolve_persona_v5(source, baseline_quest.persona_revision)
    candidate_persona = resolve_persona_v5(source, candidate_quest.persona_revision)
    baseline_profile = resolve_relationship_profile(
        source, baseline_content.binding.profile_revision
    )
    candidate_profile = resolve_relationship_profile(
        source, candidate_content.binding.profile_revision
    )
    _assert_comparable_content(
        baseline_content,
        candidate_content,
        baseline_persona,
        candidate_persona,
        baseline_profile,
        candidate_profile,
    )
    rules_only_frame = dataclasses.replace(
        candidate_content.prompt_frame,
        revision=RULES_ONLY_FRAME,
        source_digest=digest({
            "sourceFrameDigest": candidate_content.prompt_frame.source_digest,
            "archivedDialogueReference": None,
            "evaluationFrameRevision": RULES_ONLY_FRAME,
        }),
        context=dataclasses.replace(
            candidate_content.prompt_frame.context,
            archived_dialogue_reference=None,
        ),
    )
    rules_only_bundle = dataclasses.replace(
        candidate_content.prompt_bundle,
        frame_revision=RULES_ONLY_FRAME,
    )
    arms = {
        "baseline": (
            baseline_quest,
            baseline_content,
            baseline_persona,
            baseline_content.prompt_bundle,
            baseline_content.prompt_frame,
            BASE_FRAME,
        ),
        "rules_only": (
            candidate_quest,
            candidate_content,
            candidate_persona,
            rules_only_bundle,
            rules_only_frame,
            CANDIDATE_FRAME,
        ),
        "candidate": (
            candidate_quest,
            candidate_content,
            candidate_persona,
            candidate_content.prompt_bundle,
            candidate_content.prompt_frame,
            CANDIDATE_FRAME,
        ),
    }
    compiled_rows = {}
    for arm, (quest, content, persona, bundle, frame, source_frame) in arms.items():
        profile = resolve_relationship_profile(source, content.binding.profile_revision)
        compiler = compiler_for_bundle(
            bundle, frame, chapter_definition=content.definition
        )
        opening = content.definition.opening
        for case in corpus["cases"]:
            history = (
                (ChatMessage(ChatRole.ASSISTANT, opening.text),) if opening is not None else ()
            ) + messages(case["history"])
            compiled = compiler.compile_dialogue(
                persona=persona,
                relationship_profile=profile,
                prompt_input=DialoguePromptInput(
                    chapter_key=content.contract.chapter_key,
                    scene_key=content.contract.scene_key,
                    meeting_context=None,
                    history=history,
                    current_user_message=case["userMessage"],
                    prior_chapter_transcripts=archives,
                    user_display_name="민준",
                ),
                contract=content.contract,
                assets=content.assets,
                required_predecessors=quest.predecessors(CHAPTER_UID),
                chapter_uid=CHAPTER_UID,
            )
            config = registry.resolve(compiled.model_config_version)
            if (
                config.config_version != MODEL
                or config.max_retries != 0
                or config.model != "gemini-3.6-flash"
                or config.max_output_tokens != 600
                or config.reasoning_effort != "minimal"
            ):
                raise ValueError("pinned evaluation model contract changed")
            for sample in (1, 2):
                compiled_rows[case["id"], arm, sample] = {
                    "caseId": case["id"], "category": case["category"],
                    "expected": case["expected"], "arm": arm, "sample": sample,
                    "questRevision": quest.quest_revision,
                    "chapterRevision": content.definition.chapter_revision,
                    "bundleRevision": bundle.revision,
                    "personaRevision": persona.revision,
                    "profileRevision": profile.revision,
                    "chapterAssetRevision": content.assets.chapter_asset_id,
                    "frameRevision": compiled.prompt_frame_revision,
                    "sourceFrameRevision": source_frame,
                    "promptHash": compiled.prompt_hash,
                    "modelConfigVersion": config.config_version,
                    "modelConfigDigest": config.source_digest,
                    "archiveDigests": [archive.digest for archive in archives],
                    "messages": [message.as_dict() for message in compiled.messages],
                }
    rows = [
        compiled_rows[case["id"], arm, sample]
        for case in corpus["cases"]
        for sample in (1, 2)
        for arm in ARM_ORDER[sample]
    ]
    if len(rows) != MAX_CALLS:
        raise ValueError("call budget mismatch")
    baseline = {
        (row["caseId"], row["sample"]): row
        for row in rows
        if row["arm"] == "baseline"
    }
    for row in rows:
        if row["modelConfigDigest"] != baseline[row["caseId"], row["sample"]][
            "modelConfigDigest"
        ]:
            raise ValueError("paired model configs differ")
    plan = {
        "schemaVersion": "chapter-scene-memory-plan-v2",
        "maximumActorCalls": MAX_CALLS, "maximumProviderAttempts": MAX_CALLS,
        "model": "gemini-3.6-flash", "reasoningEffort": "minimal",
        "maxOutputTokensPerCall": 600, "concurrency": 4,
        "requestsHash": digest(rows), "runnerHash": digest(Path(__file__).read_text()),
        "corpusHash": digest(corpus), "provenance": corpus["provenance"],
        "requestOrder": "case-major; sample 1 forward arms; sample 2 reverse arms",
        "grading": "semantic review required; no automatic correctness claim",
        "database": False, "tts": False, "tracing": False,
    }
    output.mkdir(parents=True)
    write_json(output / "requests.json", rows)
    write_json(output / "plan.json", plan)
    return plan


def load_frozen(output: Path) -> tuple[dict, list[dict]]:
    plan = json.loads((output / "plan.json").read_text())
    rows = json.loads((output / "requests.json").read_text())
    identities = {(row["caseId"], row["arm"], row["sample"]) for row in rows}
    if (
        plan["requestsHash"] != digest(rows)
        or plan["runnerHash"] != digest(Path(__file__).read_text())
        or plan["maximumActorCalls"] != MAX_CALLS
        or plan["maximumProviderAttempts"] != MAX_CALLS
        or len(rows) != MAX_CALLS
        or len(identities) != MAX_CALLS
    ):
        raise ValueError("frozen comparison changed")
    return plan, rows


def run(root: Path, output: Path, env_file: Path) -> None:
    _, rows = load_frozen(output)
    config = LocalModelConfigRegistry(root / "data/models").resolve(MODEL)
    if config.max_retries != 0 or any(
        row["modelConfigDigest"] != config.source_digest for row in rows
    ):
        raise ValueError("frozen model config changed")
    api_key = dotenv_values(env_file).get(config.api_key_env)
    if not api_key:
        raise ValueError("configured model credential unavailable")

    def execute(row: dict) -> dict:
        started = time.monotonic()
        result = {key: value for key, value in row.items() if key != "messages"}
        result["actorCalls"] = 1
        try:
            client = build_author_client(config=config, api_key=api_key, langfuse_tracing=False)
            completion = client.complete_text_stream(
                TextAuthorRequest(
                    messages=messages(row["messages"]),
                    model_config_version=MODEL,
                    operation_name="evaluate-chapter-scene-memory",
                )
            )
            result["completion"] = dataclasses.asdict(completion)
        except Exception as exc:
            result["error"] = {
                "type": type(exc).__name__, "statusCode": getattr(exc, "status_code", None)
            }
        result["elapsedMs"] = round((time.monotonic() - started) * 1000)
        return result

    # Exclusive creation makes even a failed/partial experiment non-repeatable in place.
    with (output / "results.jsonl").open("x", encoding="utf-8") as stream:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(execute, row) for row in rows]
            for index, future in enumerate(as_completed(futures), 1):
                result = future.result()
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
                stream.flush()
                print(
                    f"{index}/{MAX_CALLS} {result['arm']} {result['caseId']} "
                    f"sample={result['sample']} {'ERROR' if 'error' in result else 'recorded'}",
                    flush=True,
                )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        print(json.dumps(prepare(ROOT, args.output), ensure_ascii=False, indent=2))
    else:
        if args.env_file is None:
            parser.error("run requires --env-file")
        run(ROOT, args.output, args.env_file)


if __name__ == "__main__":
    main()

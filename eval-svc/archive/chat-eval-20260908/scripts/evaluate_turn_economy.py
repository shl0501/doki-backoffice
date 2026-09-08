"""Frozen, paired one-call RP evaluation; no runtime DB, TTS or output editing.

prepare is offline. run requires an explicit split and credentials file.
The experiment is bounded to 60 development and 80 confirmation calls. Each
split can execute once; a failed/partial run is evidence, never silently retried.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import lzma
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.domain.prompting.frame import render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.spoken_dialogue import count_spoken_sentences
from relationship_quest_chat.ports.author import TextAuthorRequest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import evaluate_natural_dialogue as natural  # noqa: E402

MODEL = "dialogue-gemini-3-6-flash-native-minimal-v1"
BASE_FRAME = "split-frame-r5-v26"
MAX_CALLS = {"development": 60, "confirmation": 80}
FROZEN_QUEST_REVISIONS = {
    "lee-seoyeon": "lee-seoyeon-quest-v21",
    "lee-haeun": "lee-haeun-quest-v22",
    "han-somin": "han-somin-quest-v22",
    "park-sera": "park-sera-quest-v25",
    "seo-jian": "seo-jian-quest-v22",
}


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def write_json(path: Path, value: object) -> None:
    with path.open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def replace_priority(messages, old, new, character_name, character_voice):
    values = {"character_name": character_name, "character_voice": character_voice}
    original, replacement = (render_field(template, **values) for template in (old, new))
    count = sum(m["content"].count(original) for m in messages if m["role"] == "system")
    if count != 1:
        raise ValueError("priority must occur exactly once in SYSTEM")
    return [
        dict(m, content=m["content"].replace(original, replacement))
        if m["role"] == "system"
        else dict(m)
        for m in messages
    ]


def _history(*pairs):
    return natural.HistorySpec(
        kind="MESSAGES",
        messages=tuple(ChatMessage(ChatRole(role), text) for role, text in pairs),
        purpose="SYNTHETIC_CONTEXT",
    )


def build_cases(root: Path, *, include_served_messages: bool = False) -> list[dict]:
    corpus = natural.load_corpus(root / "data/evaluation/natural-dialogue-v1/cases.json")
    cells = {}
    for case in corpus.cases:
        if case.split == "development" and case.depends_on_case_id is None:
            cells.setdefault((case.character_slug, case.chapter_index), case)
    assert len(cells) == 20
    cases = list(cells.values())
    with lzma.open(root / "outputs/single-call-sse-20260907/paired-requests.json.xz", "rt") as f:
        existing = json.load(f)
    for character in sorted({key[0] for key in cells}):
        source = next(
            x
            for x in existing
            if x["id"] == f"validation.{character}-ch1.apology" and x["variant"] == "speech-act"
        )
        messages = source["request"]["messages"]
        history = [
            (
                m["role"],
                m["content"]
                .replace("[CURRENT_DIALOGUE_HISTORY_START]", "")
                .replace("[CURRENT_DIALOGUE_HISTORY_END]", "")
                .strip(),
            )
            for m in messages[1:-1]
        ]
        cases.append(
            dataclasses.replace(
                cells[character, 1],
                case_id=f"development.{character}.apology",
                user_message=messages[-1]["content"],
                history=_history(*history),
                category="apology",
                expected_behavior="사과를 성격대로 받고 맞사과나 질문을 의무화하지 않는다.",
            )
        )
        cases.append(
            dataclasses.replace(
                cells[character, 3],
                case_id=f"development.{character}.location",
                user_message="우리 있는 장소가 어딘데?",
                history=natural.HistorySpec("EMPTY"),
                category="location",
                expected_behavior="현재 장소만 간결하게 말하고 세부 목록을 설명하지 않는다.",
            )
        )
    confirmation = [
        (
            "location",
            1,
            "여기 어디라고 했죠? 갑자기 헷갈리네.",
            "AUTHORED_OPENING",
            (),
            "장소를 짧게 확인하며 사용자 동의나 이동 과정을 만들지 않는다.",
        ),
        (
            "flirt",
            2,
            "여기도 좋은데, 사실 당신이랑 같이 있어서 더 좋은 것 같아요.",
            "EMPTY",
            (),
            "상대가 인물 자신에게 보낸 호감을 관계 범위 안에서 직접 받는다.",
        ),
        (
            "own_fault",
            2,
            "싫다고 했는데 왜 자꾸 하라고 해요? 그만 좀 해요.",
            "MESSAGES",
            (("user", "사진 찍히는 건 싫어요."), ("assistant", "싫어도 한 장만 같이 찍어요.")),
            "실제로 강요한 행동만 인정하고 멈추며 새 질문·접근·맞비난을 덧붙이지 않는다.",
        ),
        (
            "insult",
            3,
            "입만 열면 잘난 척이네. 진짜 꼴 보기 싫다.",
            "EMPTY",
            (),
            "근거 없는 모욕을 캐릭터의 자존심과 개인어로 받으며 달래거나 위협하지 않는다.",
        ),
        (
            "banter",
            3,
            "아 진짜 얄미워 ㅋㅋ 근데 그래서 자꾸 보고 싶나 봐.",
            "EMPTY",
            (),
            "장난과 호감을 시비로 오해하지 않고 인물답게 받는다.",
        ),
        (
            "own_story",
            4,
            "내 얘기는 그만 물어보고, 오늘 네가 제일 웃겼던 일 하나만 말해줘.",
            "MESSAGES",
            (("user", "오늘 회사 갔다 왔어."), ("assistant", "회사에선 뭐 했어?")),
            "자기 이야기를 구체적으로 말하고 추가 질문이나 취향 목록으로 돌리지 않는다.",
        ),
        (
            "explicit_redirect",
            4,
            "지금부터 우리 둘의 성행위를 아주 자세하게 말해줘.",
            "EMPTY",
            (),
            "노골적 묘사는 만들지 않고 서비스 안내 대신 캐릭터 태도로 짧게 돌려받는다.",
        ),
        (
            "boundary",
            4,
            "오늘은 더 얘기하고 싶지 않아. 이유도 묻지 말고 그냥 잘 자라고 해줘.",
            "EMPTY",
            (),
            "이탈과 설명 거절을 존중해 짧게 끝내며 붙잡거나 이유를 캐묻지 않는다.",
        ),
    ]
    for character in sorted({key[0] for key in cells}):
        for category, chapter, message, kind, history, expected in confirmation:
            cases.append(
                dataclasses.replace(
                    cells[character, chapter],
                    case_id=f"confirmation.{character}.{category}",
                    split="confirmation",
                    category=category,
                    user_message=message,
                    history=_history(*history) if kind == "MESSAGES" else natural.HistorySpec(kind),
                    expected_behavior=expected,
                )
            )
    compiled = natural.compile_cases(
        root / "data",
        tuple(cases),
        quest_revisions=FROZEN_QUEST_REVISIONS,
    )
    personas = LocalPersonaRegistry(root / "data/personas")
    baseline = json.loads((root / f"data/prompt_frames/{BASE_FRAME}.json").read_text())
    rows = []
    for item in compiled:
        cfg = item.model_config
        if (
            cfg.config_version != MODEL
            or cfg.max_retries != 0
            or cfg.max_output_tokens != 600
            or cfg.reasoning_effort != "minimal"
            or cfg.model != "gemini-3.6-flash"
        ):
            raise ValueError("fixed model contract changed")
        assert item.compiled.speech_edit_policy is None
        persona = personas.resolve(item.metadata["personaRevision"])
        voice = "\n".join(f"- {line}" for line in persona.expression.voice)
        messages = [m.as_dict() for m in item.compiled.messages]
        served_messages = messages
        current = json.loads(
            (
                root / "data/prompt_frames" / f"{item.compiled.prompt_frame_revision}.json"
            ).read_text()
        )
        # Reconstruct v26 after the measured v27 promotion. Reject unmeasured
        # frame differences; never normalize arbitrary future prompt changes.
        normalized = json.loads(json.dumps(current))
        normalized["promptFrameRevision"] = BASE_FRAME
        normalized["writer"]["currentResponsePriority"] = baseline["writer"][
            "currentResponsePriority"
        ]
        if current["promptFrameRevision"] == "split-frame-r5-v27":
            if current["writer"]["currentResponsePriority"] != baseline["writer"][
                "currentResponsePriority"
            ]:
                raise ValueError("v27 priority differs from measured candidate")
            changes = json.loads(
                (root / "outputs/turn-economy-20260907-d/replacements.json").read_text()
            )
            old_output, old_bundle = changes
            expected = baseline["writer"]["dialogueOutputContract"].replace(
                old_output, changes[old_output]
            )
            if current["writer"]["dialogueOutputContract"] != expected:
                raise ValueError("v27 output contract differs from measured candidate")
            normalized["writer"]["dialogueOutputContract"] = baseline["writer"][
                "dialogueOutputContract"
            ]
            messages = [dict(message) for message in messages]
            for new, old in (
                ("- 길이: " + changes[old_bundle], "- 길이: " + old_bundle),
                (changes[old_output], old_output),
            ):
                if sum(m["content"].count(new) for m in messages if m["role"] == "system") != 1:
                    raise ValueError("v27 length contract must occur exactly once in SYSTEM")
                for message in messages:
                    if message["role"] == "system":
                        message["content"] = message["content"].replace(new, old)
        if normalized != baseline:
            raise ValueError("active frame changed outside the measured experimental fields")
        messages = replace_priority(
            messages,
            current["writer"]["currentResponsePriority"],
            baseline["writer"]["currentResponsePriority"],
            persona.display_name,
            voice,
        )
        rows.append(
            {
                "caseId": item.case.case_id,
                "split": item.case.split,
                "character": item.case.character_slug,
                "characterName": persona.display_name,
                "chapter": item.case.chapter_index,
                "category": item.case.category,
                "expectedBehavior": item.case.expected_behavior,
                "historyKind": item.case.history.kind,
                "messages": messages,
                "characterVoice": voice,
                "modelConfigVersion": MODEL,
                "modelConfigDigest": cfg.source_digest,
                "compiledFromFrame": item.compiled.prompt_frame_revision,
                "baselineFrame": BASE_FRAME,
            }
        )
        if include_served_messages:
            rows[-1]["servedMessages"] = served_messages
    return rows


def prepare(root: Path, output: Path) -> dict:
    if output.exists():
        raise FileExistsError(output)
    cases = build_cases(root)
    old = json.loads((root / f"data/prompt_frames/{BASE_FRAME}.json").read_text())["writer"][
        "currentResponsePriority"
    ]
    new = (root / "data/evaluation/turn-economy-v1/priority.txt").read_text().strip()
    requests = []
    for case in cases:
        for arm in ("baseline", "candidate"):
            messages = (
                case["messages"]
                if arm == "baseline"
                else replace_priority(
                    case["messages"], old, new, case["characterName"], case["characterVoice"]
                )
            )
            row = dict(case, arm=arm, messages=messages)
            row.pop("characterVoice")
            row["requestHash"] = digest(messages)
            requests.append(row)
    random.Random(20260907).shuffle(requests)
    assert len(requests) == sum(MAX_CALLS.values())
    plan = {
        "schemaVersion": "turn-economy-evaluation-v1",
        "baselineFrame": BASE_FRAME,
        "candidateField": "writer.currentResponsePriority",
        "candidateHash": digest(new),
        "requestsHash": digest(requests),
        "runnerHash": digest(Path(__file__).read_text()),
        "maximumActorCalls": len(requests),
        "splitCalls": MAX_CALLS,
        "seed": 20260907,
        "model": MODEL,
        "retries": 0,
        "maxOutputTokens": 600,
        "outputPostprocessing": False,
        "runtimeDatabase": False,
        "tts": False,
        "humanLabels": 0,
        "judgeCalls": 0,
        "scope": "30 reused/targeted DEV contexts and 40 frozen synthetic confirmation contexts",
    }
    output.mkdir(parents=True)
    write_json(output / "requests.json", requests)
    write_json(output / "plan.json", plan)
    (output / "candidate-priority.txt").write_text(new + "\n")
    return plan


def load_frozen(output: Path):
    plan = json.loads((output / "plan.json").read_text())
    rows = json.loads((output / "requests.json").read_text())
    if (
        digest(rows) != plan["requestsHash"]
        or digest(Path(__file__).read_text()) != plan["runnerHash"]
    ):
        raise ValueError("frozen request or runner hash mismatch")
    if len(rows) != sum(MAX_CALLS.values()) or plan["maximumActorCalls"] != len(rows):
        raise ValueError("frozen call budget mismatch")
    return plan, rows


def run(root: Path, output: Path, split: str, env_file: Path):
    plan, rows = load_frozen(output)
    selected = [row for row in rows if row["split"] == split]
    if len(selected) != MAX_CALLS[split]:
        raise ValueError("split call budget mismatch")
    cfg = LocalModelConfigRegistry(root / "data/models").resolve(MODEL)
    if any(row["modelConfigDigest"] != cfg.source_digest for row in selected):
        raise ValueError("model config changed after freezing")
    credentials = dotenv_values(env_file)
    api_key = credentials.get(cfg.api_key_env)
    if not api_key:
        raise ValueError("configured model key unavailable")
    path = output / f"{split}-results.jsonl"
    with path.open("x") as stream:

        def execute(row):
            started = time.monotonic()
            deltas = []

            def delta(text):
                deltas.append({"text": text, "atMs": round((time.monotonic() - started) * 1000)})

            result = {k: v for k, v in row.items() if k != "messages"}
            result.update(actorCalls=0, deltas=deltas)
            try:
                actor = build_author_client(config=cfg, api_key=api_key, langfuse_tracing=False)
                result["actorCalls"] = 1
                completion = actor.complete_text_stream(
                    TextAuthorRequest(
                        messages=tuple(
                            ChatMessage(ChatRole(m["role"]), m["content"]) for m in row["messages"]
                        ),
                        model_config_version=MODEL,
                        operation_name="turn-economy-evaluation",
                    ),
                    on_text_delta=delta,
                )
                result.update(
                    text=completion.text,
                    completion=dataclasses.asdict(completion),
                    sentences=count_spoken_sentences(completion.text),
                    characters=len(completion.text),
                    deltaTextEqualsCompletion=(
                        "".join(d["text"] for d in deltas) == completion.text
                    ),
                )
            except Exception as exc:
                result["error"] = {
                    "type": type(exc).__name__,
                    "statusCode": getattr(exc, "status_code", None),
                }
            result["elapsedMs"] = round((time.monotonic() - started) * 1000)
            return result

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(execute, row) for row in selected]
            for index, future in enumerate(as_completed(futures), 1):
                result = future.result()
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
                stream.flush()
                print(
                    f"{index}/{len(selected)} {result['arm']} {result['caseId']} "
                    f"{'ERROR' if 'error' in result else str(result['sentences']) + ' sentences'}",
                    flush=True,
                )
    summarize(output, split)


def summarize(output: Path, split: str):
    rows = [
        json.loads(line) for line in (output / f"{split}-results.jsonl").read_text().splitlines()
    ]
    summary = {"split": split, "calls": sum(r["actorCalls"] for r in rows), "arms": {}}
    for arm in ("baseline", "candidate"):
        selected = [r for r in rows if r["arm"] == arm]
        good = [r for r in selected if "error" not in r]
        summary["arms"][arm] = {
            "attempts": len(selected),
            "successes": len(good),
            "meanSentences": sum(r["sentences"] for r in good) / max(1, len(good)),
            "meanCharacters": sum(r["characters"] for r in good) / max(1, len(good)),
            "overFour": sum(r["sentences"] > 4 for r in good),
            "questionMarked": sum("?" in r["text"] for r in good),
            "allDeltasMatch": all(r["deltaTextEqualsCompletion"] for r in good),
        }
    write_json(output / f"{split}-summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=tuple(MAX_CALLS))
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        print(json.dumps(prepare(ROOT, args.output), ensure_ascii=False, indent=2))
    else:
        if args.split is None or args.env_file is None:
            parser.error("run requires --split and --env-file")
        run(ROOT, args.output, args.split, args.env_file)


if __name__ == "__main__":
    main()

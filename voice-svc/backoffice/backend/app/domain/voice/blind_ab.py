"""A/B run rules: blind assignment, per-line generation jobs, the scoring CSV template.

Source: voice-lab/evaluation/ab/run.mjs. Design: docs/ARCHITECTURE.md §블라인드 평가.
The default RNG is cryptographically secure (``secrets.randbelow(2)``); tests inject one.
"""

import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ._js import UNDEFINED, is_integer, is_nullish, is_number, js_str, prop
from .errors import VoiceDomainError

Random = Callable[[], Any]
CONDITIONS = ("baseline", "routed")


def _secure_bit() -> int:
    return secrets.randbelow(2)


def choose_blind_mapping(random: Random | None = None) -> dict[str, str]:
    draw = (random or _secure_bit)()
    if is_number(draw) and draw == 0:
        return {"A": "baseline", "B": "routed"}
    return {"A": "routed", "B": "baseline"}


def choose_blind_mappings(repetitions: Any, random: Random | None = None) -> list[dict[str, Any]]:
    """One independently drawn mapping per repetition: ``{repetition, A, B}``."""

    if not is_integer(repetitions) or repetitions < 1:
        raise VoiceDomainError("반복 횟수는 1 이상의 정수여야 합니다.")
    return [
        {"repetition": index + 1, **choose_blind_mapping(random)}
        for index in range(int(repetitions))
    ]


def build_generation_jobs(
    lines: Sequence[Mapping[str, Any]],
    profile_ids: Sequence[str],
    baseline_profile_id: str,
    mapping: Any,
) -> list[dict[str, Any]]:
    """Line x {A, B} -> job. Baseline = neutral profile + plain text; routed = classified
    profile + cue-annotated text."""

    known = set(profile_ids)
    if baseline_profile_id not in known:
        raise VoiceDomainError("baseline profile을 찾을 수 없습니다.")
    a, b = prop(mapping, "A"), prop(mapping, "B")
    if a not in CONDITIONS or b not in CONDITIONS or a == b:
        raise VoiceDomainError("A/B 매핑이 잘못되었습니다.")
    jobs = []
    for line in lines:
        if prop(line, "selected_profile_id") not in known:
            raise VoiceDomainError(
                f"줄 {js_str(prop(line, 'index'))}의 routed profile을 찾을 수 없습니다."
            )
        for letter in ("A", "B"):
            condition = mapping[letter]
            baseline = condition == "baseline"
            job = {
                "letter": letter,
                "condition": condition,
                "line_index": prop(line, "index"),
                "profile_id": baseline_profile_id if baseline else line["selected_profile_id"],
            }
            text = prop(line, "text" if baseline else "annotated_text")
            if text is not UNDEFINED:
                job["text"] = text
            jobs.append(job)
    return jobs


_HEADER = [
    "repeat", "file_a", "file_b", "emotion_fit_a_1_5", "emotion_fit_b_1_5",
    "same_person_a_1_5", "same_person_b_1_5", "naturalness_a_1_5", "naturalness_b_1_5",
    "pronunciation_a_1_5", "pronunciation_b_1_5", "not_overacted_a_1_5", "not_overacted_b_1_5",
    "overall_preference_a_or_b", "notes",
]  # fmt: skip


def _csv_cell(value: Any) -> str:
    text = "" if is_nullish(value) else js_str(value)
    return f'"{text.replace(chr(34), chr(34) * 2)}"' if re.search(r'[",\r\n]', text) else text


def evaluation_csv(mappings: Any, repetitions: int) -> str:
    """Scoring sheet: A/B file names and five score columns per repetition; conditions are never
    written (``mappings`` is accepted but unused)."""

    rows: list[list[Any]] = [_HEADER]
    repetition = 1
    while repetition <= repetitions:
        suffix = f"{repetition:02d}"
        rows.append([suffix, f"A-{suffix}.mp3", f"B-{suffix}.mp3", *[""] * 12])
        repetition += 1
    rows += [
        [],
        ["answer_key_location", "answer-key.json"],
        ["blind_evaluation", "Finish scoring before opening the answer key."],
    ]
    return "\n".join(",".join(_csv_cell(cell) for cell in row) for row in rows) + "\n"

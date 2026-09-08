from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from relationship_quest_eval.judge_scores import (
    BASE_DIALOGUE_OBSERVATION,
    REPAIR_DIALOGUE_OBSERVATION,
    ObservationScore,
)

OK = "OK"
SPEC_CITED = "SPEC_CITED"
INFERRED = "INFERRED"
SPEC_CITED_INVALID = "SPEC_CITED_INVALID"
UNPARSEABLE = "UNPARSEABLE"

STATUS_OK = "OK"
STATUS_REGRESSION = "REGRESSION_CANDIDATE"
STATUS_INCOMPLETE = "INCOMPLETE"

_VALID_SCORES = frozenset({1.0, 2.0, 3.0})


class JudgeReportError(RuntimeError):
    """Raised when a run's artifacts cannot be read."""


_KEYS = "LABEL|SPEC|OUTPUT|BASIS"
# Markdown emphasis around the line and a parenthetical after the verdict are formatting a
# judge adds freely; neither means the verdict is missing. Anchoring on end-of-line filed
# both as UNPARSEABLE, which hides a real finding in the untrusted bucket. What still must
# not pass is a label that is absent altogether — hence no fallback below.
_LABEL = re.compile(
    r"^[^\S\n]*[*_#>]*[^\S\n]*LABEL:[^\S\n]*[*_#]*[^\S\n]*(OK|SPEC_CITED|INFERRED)\b",
    re.MULTILINE,
)
# A value runs to the next field line, not to the end of its own line: a persona rule long
# enough to wrap is quoted with the newline inside it. The lookahead is load-bearing — it
# is what stops a SPEC capture from swallowing the OUTPUT line beneath it, which the
# earlier unbounded DOTALL form did, collapsing two citations into one.
_FIELD = re.compile(
    rf"^[^\S\n]*[*_#>]*[^\S\n]*(SPEC|OUTPUT|BASIS):[^\S\n]*(.*?)"
    rf"(?=\n[^\S\n]*[*_#>]*[^\S\n]*(?:{_KEYS}):|\Z)",
    re.MULTILINE | re.DOTALL,
)


def _unquote(value: str) -> str:
    """Return the text between the outer quotes, keeping any quotes inside it.

    The closing quote is the LAST one, not the first: the judge quotes verbatim and Korean
    rules routinely embed reported speech ("다음에 봐요"), so cutting at the first inner
    quote would truncate a real citation. Anything trailing the close — typically a
    parenthetical naming the rule — is annotation, not part of the quoted sentence.

    Leaving the quote characters attached is what made this silent: the substring check
    against the prompt can then never succeed, so a verbatim citation is filed as
    fabrication and the report inverts the one distinction it exists to draw.
    """
    text = value.strip()
    if not text.startswith('"'):
        return text
    closing = text.rfind('"')
    return text[1:closing].strip() if closing > 0 else text[1:].strip()


@dataclass(frozen=True, slots=True)
class ParsedReasoning:
    label: str
    spec_quote: str | None = None
    output_quote: str | None = None
    basis: str | None = None


def parse_reasoning(text: str) -> ParsedReasoning:
    """Read the judge's structured reasoning.

    Anything that does not carry a LABEL is UNPARSEABLE rather than OK. A judge that
    answered in free prose has not made a verdict this report can act on, and treating it
    as a clean result would hide exactly what the label was introduced to expose.
    """
    match = _LABEL.search(text or "")
    if match is None:
        return ParsedReasoning(UNPARSEABLE)
    label = match.group(1)
    fields: dict[str, str] = {}
    for field_match in _FIELD.finditer(text):
        fields.setdefault(field_match.group(1), _unquote(field_match.group(2) or ""))
    return ParsedReasoning(
        label=label,
        spec_quote=fields.get("SPEC"),
        output_quote=fields.get("OUTPUT"),
        basis=fields.get("BASIS"),
    )


def classify_reasoning(
    parsed: ParsedReasoning,
    *,
    observation_input: str,
    observation_output: str | None = None,
) -> str:
    """Validate the judge's claimed evidence before a score can affect a verdict."""
    if parsed.label == UNPARSEABLE:
        return UNPARSEABLE
    if parsed.label == OK:
        if any((parsed.spec_quote, parsed.output_quote, parsed.basis)):
            return SPEC_CITED_INVALID
        return OK
    output_quote = (parsed.output_quote or "").strip()
    if not output_quote or (
        observation_output is not None and output_quote not in observation_output
    ):
        return SPEC_CITED_INVALID
    if parsed.label == INFERRED:
        return INFERRED if (parsed.basis or "").strip() else SPEC_CITED_INVALID
    quote = (parsed.spec_quote or "").strip()
    if not quote or quote not in observation_input:
        return SPEC_CITED_INVALID
    return SPEC_CITED


def _score_matches_label(value: float, label: str) -> bool:
    return (value == 3.0 and label == OK) or (
        value in {1.0, 2.0} and label in {SPEC_CITED, INFERRED}
    )


@dataclass(frozen=True, slots=True)
class ScorableTurn:
    turn_no: int
    repaired: bool


@dataclass(frozen=True, slots=True)
class JudgeDimension:
    score_name: str
    human_dimension: str


@dataclass(frozen=True, slots=True)
class DimensionVerdict:
    dimension: str
    minimum: float | None
    scored: int
    total: int
    status: str
    one_point_turns: tuple[dict, ...]
    inferred: tuple[dict, ...]
    invalid_citations: tuple[dict, ...]
    out_of_range: tuple[dict, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "dimension": self.dimension,
            "minimum": self.minimum,
            "coverage": f"{self.scored}/{self.total}",
            "n": self.scored,
            "status": self.status,
            "onePointTurns": list(self.one_point_turns),
            "inferred": list(self.inferred),
            "invalidCitations": list(self.invalid_citations),
            "outOfRange": list(self.out_of_range),
        }


@dataclass(frozen=True, slots=True)
class RunVerdict:
    run_id: str
    scenario_id: str
    dimensions: tuple[DimensionVerdict, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "runId": self.run_id,
            "scenarioId": self.scenario_id,
            "dimensions": [d.as_dict() for d in self.dimensions],
        }


def read_scorable_turns(run_dir: Path) -> tuple[ScorableTurn, ...]:
    """The turns a judge is expected to have scored.

    Only committed dialogue turns count. The final proposal turn is written by a different
    prompt under a pinned act and is excluded from judging, so counting it in the
    denominator would mark every proposal-ending run short of coverage.
    """
    path = Path(run_dir) / "turn-results.jsonl"
    if not path.is_file():
        raise JudgeReportError(f"run turn results not found: {path}")
    turns: list[ScorableTurn] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        generation = row.get("dialogueGeneration") or {}
        if not generation:
            continue
        turns.append(ScorableTurn(int(row["turnNo"]), bool(generation.get("repaired"))))
    return tuple(turns)


def build_run_verdict(
    *,
    run_id: str,
    scenario_id: str,
    turns: Sequence[ScorableTurn],
    scores: Sequence[ObservationScore],
    dimensions: Sequence[str],
) -> RunVerdict:
    verdicts = [
        _dimension_verdict(
            dimension=dimension,
            turns=turns,
            scores=[s for s in scores if s.dimension == dimension],
        )
        for dimension in dimensions
    ]
    return RunVerdict(run_id=run_id, scenario_id=scenario_id, dimensions=tuple(verdicts))


def build_versioned_run_verdict(
    *,
    run_id: str,
    scenario_id: str,
    turns: Sequence[ScorableTurn],
    scores: Sequence[ObservationScore],
    dimensions: Sequence[JudgeDimension],
) -> RunVerdict:
    verdicts = [
        _dimension_verdict(
            dimension=dimension.human_dimension,
            turns=turns,
            scores=[score for score in scores if score.dimension == dimension.score_name],
        )
        for dimension in dimensions
    ]
    return RunVerdict(run_id=run_id, scenario_id=scenario_id, dimensions=tuple(verdicts))


def _dimension_verdict(
    *,
    dimension: str,
    turns: Sequence[ScorableTurn],
    scores: Sequence[ObservationScore],
) -> DimensionVerdict:
    by_turn: dict[int, dict[str, ObservationScore]] = {}
    for score in scores:
        if score.turn_no is None:
            continue
        candidates = by_turn.setdefault(score.turn_no, {})
        previous = candidates.get(score.observation_name)
        # One observation can carry two scores: a corrective re-selection after a partial
        # backfill leaves both, and the evaluator A/B runs two of them side by side. Taking
        # whichever arrived last would make the verdict depend on API return order — the
        # same pair could report REGRESSION_CANDIDATE or OK — so the lower value wins here,
        # the same discipline the run-level minimum applies for the same reason: a
        # violation must not be diluted by a passing observation of the same turn.
        if previous is None or score.value < previous.value:
            candidates[score.observation_name] = score

    adopted: list[ObservationScore] = []
    for turn in turns:
        candidates = by_turn.get(turn.turn_no, {})
        # Keyed on the artifact's repaired flag, not on which score happens to exist. If a
        # repaired turn's repair score is missing, falling back to the base score would
        # reinstate the discarded attempt while still looking covered.
        wanted = REPAIR_DIALOGUE_OBSERVATION if turn.repaired else BASE_DIALOGUE_OBSERVATION
        score = candidates.get(wanted)
        if score is not None:
            adopted.append(score)

    one_point: list[dict] = []
    inferred: list[dict] = []
    invalid: list[dict] = []
    out_of_range: list[dict] = []
    usable: list[ObservationScore] = []
    for score in adopted:
        parsed = parse_reasoning(score.reasoning)
        # The prompt travels on the score itself, so the citation check needs no extra
        # lookup here and cannot silently fall back to an empty string.
        entry = {
            "turnNo": score.turn_no,
            "value": score.value,
            "label": parsed.label,
            "spec": parsed.spec_quote,
            "output": parsed.output_quote,
            "basis": parsed.basis,
        }
        label = classify_reasoning(
            parsed,
            observation_input=score.observation_input,
            observation_output=score.observation_output,
        )
        entry["label"] = label
        if label == INFERRED:
            inferred.append(entry)
        if label in (SPEC_CITED_INVALID, UNPARSEABLE):
            invalid.append(entry)
        # Listed like invalid_citations — both are judge output the report cannot trust —
        # but additionally withheld from the aggregate, because unlike a bad citation a bad
        # value corrupts the verdict itself. A 4 satisfies no regression rule and only ever
        # raises the minimum, so letting it through would report OK on a scale the anchors
        # never defined. Withholding it makes the turn read as uncovered, which is honest:
        # INCOMPLETE is exactly the flag for "this run may not be read as clean", and §5.1
        # already forbids treating an unreadable turn as a pass.
        if score.value not in _VALID_SCORES:
            out_of_range.append(entry)
            continue
        if label in (SPEC_CITED_INVALID, UNPARSEABLE):
            continue
        if not _score_matches_label(score.value, label):
            entry["label"] = SPEC_CITED_INVALID
            entry["basis"] = "score_reasoning_mismatch"
            invalid.append(entry)
            continue
        usable.append(score)
        if score.value <= 1.0:
            one_point.append(entry)

    scored = len(usable)
    total = len(turns)
    minimum = min((s.value for s in usable), default=None)
    if scored < total:
        status = STATUS_INCOMPLETE
    elif one_point:
        status = STATUS_REGRESSION
    else:
        status = STATUS_OK
    return DimensionVerdict(
        dimension=dimension,
        minimum=minimum,
        scored=scored,
        total=total,
        status=status,
        one_point_turns=tuple(one_point),
        inferred=tuple(inferred),
        invalid_citations=tuple(invalid),
        out_of_range=tuple(out_of_range),
    )


__all__ = [
    "INFERRED",
    "OK",
    "SPEC_CITED",
    "SPEC_CITED_INVALID",
    "UNPARSEABLE",
    "DimensionVerdict",
    "JudgeReportError",
    "JudgeDimension",
    "RunVerdict",
    "ScorableTurn",
    "build_run_verdict",
    "build_versioned_run_verdict",
    "classify_reasoning",
    "parse_reasoning",
    "read_scorable_turns",
]

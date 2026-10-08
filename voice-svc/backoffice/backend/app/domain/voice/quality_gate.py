"""Content and naturalness gates: did the clip say the script, and does it sound like speech.

Ported from emotion-goldset (gate_spec v15: ``goldset/evals/asr.py``, ``goldset/gates/clarity.py``).
Both are independent of the emotion: a clip can carry the right acoustic signature and still have
swallowed a word, repeated one, or broken into noise.

    transcript  the ASR transcript against the tag-free script, split in two rates
                miss = (substituted + deleted) / reference length   — script units lost
                ins  = inserted / reference length                  — sounds not in the script
    mos         predicted naturalness (UTMOS)

Like the emotion gate, nothing is tuned by hand: the marks are read off the same speaker's
neutral pool — miss and ins at its 95th percentile, MOS at its 5th. Units are characters for
ko/ja/zh and words otherwise.

Pure: no numpy, no models. The models live behind ``QualityPort``.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from ._js import is_finite
from .literature_gate import percentile

CHARACTER_LANGUAGES = ("ko", "ja", "zh")
TRANSCRIPT_POOL_PERCENTILE = 95
MOS_POOL_PERCENTILE = 5
MIN_POOL_CLIPS = 30

_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")
_JA_DIGITS = str.maketrans("0123456789", "〇一二三四五六七八九")
_kakasi: Any = None
# Dashes join words in English scripts ("stayed—because"); dropped outright they glue two words into
# one, which reads as a substitution plus an insertion. They are word boundaries.
_DASH = re.compile(r"[‐-―−-]+")


def _ja_reading(text: str) -> str:
    """Japanese writes one word several ways (ほんとに/本当に, さおり/サオリ, 八時/8時), and a
    transcript rarely picks the script's spelling — compared character by character, a clip that
    was read correctly loses content it never lost. Both sides are turned into their hiragana
    reading first. A wrong reading guess cancels out wherever both sides share the spelling."""

    global _kakasi
    if _kakasi is None:
        try:
            import pykakasi
        except ImportError as error:  # falling back to spelling would silently move the gate
            raise RuntimeError("the ja transcript gate needs pykakasi (the ml extra)") from error
        _kakasi = pykakasi.kakasi()
    reading = "".join(item["hira"] for item in _kakasi.convert(text.translate(_JA_DIGITS)))
    return reading.replace("ー", "")


def normalize(text: Any, language: str) -> str:
    """NFKC, lower-case, dashes to spaces, no punctuation; ja goes to its reading first.

    CJK languages also drop spaces (they are not content)."""

    folded = unicodedata.normalize("NFKC", str(text)).lower()
    if language.split("-")[0] == "ja":
        folded = _ja_reading(folded)
    folded = _PUNCTUATION.sub("", _DASH.sub(" ", folded))
    folded = _WHITESPACE.sub(" ", folded).strip()
    return folded.replace(" ", "") if language in CHARACTER_LANGUAGES else folded


def _units(text: str, language: str) -> list[str]:
    return list(text) if language in CHARACTER_LANGUAGES else text.split()


def edit_counts(reference: list[str], hypothesis: list[str]) -> dict[str, int]:
    """Substitutions, deletions and insertions of one minimum-edit alignment.

    Ties are broken substitution first, then deletion: an equal-cost alignment that calls a
    swapped unit "lost" rather than "one lost and one extra" keeps ``ins`` for real extra sound.
    """

    rows, cols = len(reference) + 1, len(hypothesis) + 1
    cost = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        cost[i][0] = i
    for j in range(cols):
        cost[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            same = reference[i - 1] == hypothesis[j - 1]
            cost[i][j] = min(
                cost[i - 1][j - 1] + (0 if same else 1), cost[i - 1][j] + 1, cost[i][j - 1] + 1
            )
    counts = {"hits": 0, "substitutions": 0, "deletions": 0, "insertions": 0}
    i, j = len(reference), len(hypothesis)
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            same = reference[i - 1] == hypothesis[j - 1]
            if cost[i][j] == cost[i - 1][j - 1] + (0 if same else 1):
                counts["hits" if same else "substitutions"] += 1
                i, j = i - 1, j - 1
                continue
        if i > 0 and cost[i][j] == cost[i - 1][j] + 1:
            counts["deletions"] += 1
            i -= 1
        else:
            counts["insertions"] += 1
            j -= 1
    return counts


def split_rates(script: Any, transcript: Any, language: str) -> dict[str, Any] | None:
    """``{miss_rate, ins_rate, n_ref}`` of a transcript against its script (``None``: no script)."""

    reference = _units(normalize(script, language), language)
    if not reference:
        return None
    hypothesis = _units(normalize(transcript, language), language)
    if not hypothesis:
        return {"miss_rate": 1.0, "ins_rate": 0.0, "n_ref": len(reference)}
    counts = edit_counts(reference, hypothesis)
    return {
        "miss_rate": (counts["substitutions"] + counts["deletions"]) / len(reference),
        "ins_rate": counts["insertions"] / len(reference),
        "n_ref": len(reference),
    }


def quality_thresholds(
    pool: Iterable[Mapping[str, Any]], *, language: str
) -> dict[str, dict[str, Any]]:
    """Pass marks from the neutral pool. ``pool`` rows are ``{script, transcript?, mos?}``.

    A gate whose measurement is missing from too much of the pool gets no entry (and does not
    judge): a mark read off a handful of clips would block on noise.
    """

    rows = list(pool)
    out: dict[str, dict[str, Any]] = {}
    rates = [
        rate
        for row in rows
        if row.get("transcript") is not None
        and (rate := split_rates(row.get("script"), row["transcript"], language)) is not None
    ]
    if len(rates) >= MIN_POOL_CLIPS:
        out["transcript"] = {
            "miss_max": round(
                percentile([r["miss_rate"] for r in rates], TRANSCRIPT_POOL_PERCENTILE), 4
            ),
            "ins_max": round(
                percentile([r["ins_rate"] for r in rates], TRANSCRIPT_POOL_PERCENTILE), 4
            ),
            "n_pool": len(rates),
        }
    scores = [float(row["mos"]) for row in rows if is_finite(row.get("mos"))]
    if len(scores) >= MIN_POOL_CLIPS:
        out["mos"] = {
            "min": round(percentile(scores, MOS_POOL_PERCENTILE), 3),
            "pool_median": round(percentile(scores, 50), 3),
            "n_pool": len(scores),
        }
    return out


def judge_transcript(
    script: Any, transcript: Any, marks: Mapping[str, Any] | None, *, language: str
) -> dict[str, Any]:
    """``ok`` when both rates are within the pool's marks; ``unmeasured`` never blocks."""

    if not marks or transcript is None:
        return {"passed": True, "verdict": "unmeasured"}
    rates = split_rates(script, transcript, language)
    if rates is None:
        return {"passed": True, "verdict": "unmeasured"}
    missed = rates["miss_rate"] > marks["miss_max"]
    extra = rates["ins_rate"] > marks["ins_max"]
    passed = not missed and not extra
    return {
        "passed": passed,
        "verdict": "ok" if passed else "garbled",
        "reason": None if passed else ("miss" if missed else "insertion"),
        "miss": round(rates["miss_rate"], 4),
        "ins": round(rates["ins_rate"], 4),
        "miss_max": marks["miss_max"],
        "ins_max": marks["ins_max"],
        "transcript": str(transcript),
    }


def judge_mos(score: Any, marks: Mapping[str, Any] | None) -> dict[str, Any]:
    if not marks or not is_finite(score):
        return {"passed": True, "verdict": "unmeasured"}
    passed = float(score) >= marks["min"]
    return {
        "passed": passed,
        "verdict": "ok" if passed else "unnatural",
        "mos": round(float(score), 3),
        "min": marks["min"],
    }

"""Evaluation-only historical turn budgets for pinned golden datasets.

**This is not a serving turn limit.** The active serving/runtime budget is
`relationship_quest_chat.domain.chapter.limits.CHAPTER_TURN_LIMIT` (currently 10)
and nothing in this module may be used to serve a live chapter.

Why this exists: every golden/evaluation dataset under `data/evaluation/` was
authored and pinned under a historical 15-turn chapter template. Those datasets
are immutable replay evidence — they must stay loadable without editing or
re-publishing their data. Before this module the loaders validated those
historical scenarios against *live* serving objects
(`CoreChapterTemplate.bootstrap().turn_limit`, `ChapterContract.turn_limit`),
so shrinking the serving budget to 10 retroactively invalidated 15-turn
scenarios that were perfectly valid when authored.

Decoupling validation from the serving constant is what lets the serving budget
change freely without rewriting history.

If a future dataset is authored under a different budget, add its template
version here rather than reintroducing a bare literal at a call site.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import CoreChapterTemplate, JudgeRuleSet

from relationship_quest_eval.chapter_identity import evaluation_chapter_uid

#: Budget every currently pinned golden/evaluation dataset was authored under.
HISTORICAL_EVAL_TURN_LIMIT: Final[int] = 15


def historical_eval_turn_limit(chapter_template_version: str | None = None) -> int:
    """Turn budget a pinned dataset was authored under.

    `chapter_template_version` is the manifest's `chapterTemplateVersion` when the
    dataset carries one. Datasets that predate that field (ch2/ch3 golden sets)
    pass `None` and take the same budget. Every currently pinned dataset was
    authored under one 15-turn template, so the parameter is accepted for call-site
    clarity and future divergence but does not yet branch. When a dataset arrives
    under a different budget, map it here rather than adding a literal at a caller.
    """

    del chapter_template_version
    return HISTORICAL_EVAL_TURN_LIMIT


def historical_eval_contract(contract: ChapterContract) -> ChapterContract:
    """Re-budget a live chapter contract for historical dataset replay.

    Replaying a pinned 15-turn scenario needs a contract whose `turn_limit` matches
    the budget the scenario was authored under; otherwise the runtime closes input
    at the current serving limit partway through and the replay dies mid-transcript.

    Only the budget changes. Gates, routers, versions, and completion events stay
    exactly as authored, so the replay still asserts real chapter behavior.

    **Evaluation-only.** Never use the result to serve a live chapter.
    """

    return replace(contract, turn_limit=HISTORICAL_EVAL_TURN_LIMIT)


def historical_eval_judge_rules(rules: JudgeRuleSet) -> JudgeRuleSet:
    """`JudgeRuleSet` re-budgeted for historical dataset replay (evaluation-only).

    `ChapterJudge` rejects a template and rule set whose turn limits disagree, so a
    historical template must be paired with historical judge rules. Only the budget
    changes; every scoring threshold stays as the dataset pinned it.
    """

    return replace(rules, turn_limit=HISTORICAL_EVAL_TURN_LIMIT)


def historical_eval_template(
    template: CoreChapterTemplate | None = None,
) -> CoreChapterTemplate:
    """`CoreChapterTemplate` at the historical eval budget (evaluation-only)."""

    base = template or replace(
        CoreChapterTemplate.bootstrap(),
        next_chapter_uid=evaluation_chapter_uid("FIRST_DATE_MUSICAL"),
    )
    return replace(base, turn_limit=HISTORICAL_EVAL_TURN_LIMIT)


__all__ = [
    "HISTORICAL_EVAL_TURN_LIMIT",
    "historical_eval_contract",
    "historical_eval_judge_rules",
    "historical_eval_template",
    "historical_eval_turn_limit",
]

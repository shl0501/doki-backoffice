"""Voice production — how a Voice's publish candidates (emotion model rows) come to exist.

Two methods, one interface. What happens after (review, draft, publish) is the same for both.

- **Base only** (current): the baseline itself is the one candidate, under ``neutral``. The product
  speaks every line with one voice and carries the emotion in drama-3 directives (voice-svc
  ``b3a738d``, ``CLASSIFY_STRATEGY=jev``), so there is nothing to generate. No Fish call.
- **Emotion clone jobs** (retired 2026-10-21): a generation job ran the s2.1 pipeline on the
  operator's worker and cloned one model per emotion axis. With drama-3 a listener could not tell
  an emotion clone from the base under the same directive (10 lines × 3 takes, pairwise), and the
  literature gate passed 17/30 clone takes vs 15/30 base takes. New jobs and resumes are refused;
  old jobs, runs and their candidates stay readable.

Design: ``docs/ARCHITECTURE.md`` §Voice 생성 방식.
"""

from typing import Any, Protocol

from app.api.errors import ApiError

EMOTION_CLONE_JOBS_RETIRED = (
    "생성 잡(s2.1 감정 클론)은 2026-10-21 폐기됐습니다 — "
    "POST /voices/:id/baselines/:baseline_id/base-candidate 로 base 를 발행 후보로 올리세요."
)


class VoiceProduction(Protocol):
    name: str
    retired: bool

    async def produce(self, voice_id: Any, baseline_id: Any, body: Any = None) -> Any: ...


class BaseOnlyProduction:
    """The baseline's own Fish reference as an approved ``neutral`` candidate (idempotent)."""

    name = "base_only"
    retired = False

    def __init__(self, ledger: Any) -> None:
        self._ledger = ledger

    async def produce(self, voice_id: Any, baseline_id: Any, body: Any = None) -> Any:
        return await self._ledger.ensure_base_candidate(voice_id, baseline_id, body)


class EmotionCloneJobsProduction:
    """Retired: the generation-job path. Kept so the refusal has one place and one message."""

    name = "emotion_clone_jobs"
    retired = True

    async def produce(self, voice_id: Any = None, baseline_id: Any = None, body: Any = None) -> Any:
        raise ApiError(410, EMOTION_CLONE_JOBS_RETIRED)

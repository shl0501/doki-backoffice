from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
)

_CHAPTER_UID_BY_KEY = {
    "FIRST_MEETING_CAFE": UUID("e1000000-0000-4000-8000-000000000001"),
    "FIRST_DATE_MUSICAL": UUID("e1000000-0000-4000-8000-000000000002"),
    "SOME_DATE_YAJANG": UUID("e1000000-0000-4000-8000-000000000003"),
}
_CHAPTER_KEY_BY_UID = {uid: key for key, uid in _CHAPTER_UID_BY_KEY.items()}


def evaluation_chapter_uid(chapter_key: str) -> UUID:
    try:
        return _CHAPTER_UID_BY_KEY[chapter_key]
    except KeyError as error:
        raise ValueError(f"unknown evaluation chapter key: {chapter_key}") from error


def evaluation_chapter_key(chapter_uid: UUID) -> str:
    try:
        return _CHAPTER_KEY_BY_UID[chapter_uid]
    except KeyError as error:
        raise ValueError(f"unknown evaluation chapter uid: {chapter_uid}") from error


@dataclass(frozen=True, slots=True)
class EvaluationChapterDialogueArchive(ChapterDialogueArchive):
    """UID-backed archive with the immutable evaluation-v1 digest representation.

    `quest_session_id`는 평가에만 있다. 서빙은 계보를 `carryover_from_run_id` 사슬로
    표현하므로 회차 식별자를 들지 않지만, pin된 골든 데이터셋과 Langfuse 출력 스키마가
    이 키를 계약으로 갖고 있어 평가 쪽 표현에는 남는다.
    """

    quest_session_id: str = ""

    def __post_init__(self) -> None:
        # `slots=True` 데이터클래스는 새 클래스 객체로 갈아치워지므로 인자 없는 `super()`의
        # 클로저가 옛 클래스를 가리킨다 — 부모 훅을 이름으로 부른다.
        ChapterDialogueArchive.__post_init__(self)
        if not self.quest_session_id.strip():
            raise ChapterTranscriptViolation("evaluation archive requires a quest session id")

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "questSessionId": self.quest_session_id,
            "runId": self.run_id,
            "chapterId": evaluation_chapter_key(self.chapter_uid),
            "resultingStage": self.resulting_stage.value,
            "messages": [message.as_dict() for message in self.messages],
        }


__all__ = [
    "EvaluationChapterDialogueArchive",
    "evaluation_chapter_key",
    "evaluation_chapter_uid",
]

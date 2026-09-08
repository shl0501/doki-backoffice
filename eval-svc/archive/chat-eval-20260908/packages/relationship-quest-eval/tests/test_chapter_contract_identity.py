from __future__ import annotations

from importlib import import_module
from uuid import UUID


def test_cross_chapter_evaluation_indexes_contracts_by_chapter_key() -> None:
    journey = import_module("relationship_quest_eval.cross_chapter_journey")

    assert tuple(journey._CONTRACTS) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert all(
        chapter_key == contract.chapter_key
        for chapter_key, contract in journey._CONTRACTS.items()
    )


def test_evaluation_chapter_identity_translates_authored_keys_to_fixed_uids() -> None:
    identity = import_module("relationship_quest_eval.chapter_identity")

    expected_uid = UUID("e1000000-0000-4000-8000-000000000001")
    assert identity.evaluation_chapter_uid("FIRST_MEETING_CAFE") == expected_uid
    assert identity.evaluation_chapter_key(expected_uid) == "FIRST_MEETING_CAFE"

"""``emotion_script_lines`` against a disposable PostgreSQL: CRUD, uniqueness, pools, seed."""

import json
import uuid
from typing import Any

import pytest

from app.api.errors import ApiError
from app.commands.seed_emotion_scripts import validate_script_seed
from app.db.emotion_script_seeds import ScriptSeedBundle, seed_emotion_script_bundles
from app.db.emotion_scripts_repository import EmotionScriptsRepository
from app.db.session import Database
from app.domain.voice.emotion_map import EMOTION_IDS
from app.resources import EMOTION_SCRIPT_SEED_DIR
from app.services import emotion_scripts as service

PLAIN = (
    "오늘 회의는 세 가지 안건을 순서대로 다룰 예정이야. "
    "먼저 지난주에 정리한 자료부터 같이 확인해 보자."
)
TAGGED = (
    "[sobbing]오빠, 안돼!! 왜 벌써 간거야. 나는 혼자 어떻게 살라고 오빠, "
    "제발 한 번만 다시 돌아와 줘."
)


def line(**overrides: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "language": "ko",
        "kind": "emotion",
        "emotion": "sad",
        "text": PLAIN,
        "position": 0,
        "enabled": True,
        **overrides,
    }


async def test_crud_unique_and_schema_checks(database: Database) -> None:
    repo = EmotionScriptsRepository(database)
    created = await repo.create(line())
    assert created["language"] == "ko" and created["enabled"] is True

    with pytest.raises(ApiError) as duplicate:
        await repo.create(line())
    assert duplicate.value.status == 409
    # The validation pool is unique per language too (nulls not distinct on emotion).
    await repo.create(line(kind="validation", emotion=None))
    with pytest.raises(ApiError):
        await repo.create(line(kind="validation", emotion=None))

    updated = await repo.update(created["id"], text=TAGGED, position=3, enabled=False)
    assert updated is not None
    assert (updated["text"], updated["position"], updated["enabled"]) == (TAGGED, 3, False)
    assert updated["updated_at"] >= created["updated_at"]
    assert await repo.update(str(uuid.uuid4()), enabled=True) is None
    assert await repo.delete(created["id"]) is True
    assert await repo.delete(created["id"]) is False

    for bad in (
        line(language="Korean"),
        line(kind="signature"),
        line(kind="validation", emotion="sad"),
        line(kind="emotion", emotion=None),
        line(text="   "),
    ):
        with pytest.raises(Exception, match="check|violates"):
            await repo.create(bad)


async def test_pools_keep_position_order_and_skip_disabled(database: Database) -> None:
    repo = EmotionScriptsRepository(database)
    await repo.create(
        line(
            text="둘째 줄 문장이다. 이 줄도 마흔두 글자를 넘겨야 하니까 조금 더 길게 적어 둔다.",
            position=1,
        )
    )
    await repo.create(line(text=TAGGED, position=0))
    await repo.create(
        line(
            text="꺼진 줄은 풀에서 빠진다. 이 줄도 마흔두 글자를 넘겨야 하니까 길게 적어 둔다.",
            position=2,
            enabled=False,
        )
    )
    await repo.create(line(kind="validation", emotion=None, text=PLAIN, position=0))
    await repo.create(
        line(
            language="en",
            text="An English line for the same axis, long enough to pass.",
            position=0,
        )
    )

    pools = await repo.pools("ko")
    assert list(pools["emotions"]) == ["sad"]
    assert pools["emotions"]["sad"][0] == TAGGED and len(pools["emotions"]["sad"]) == 2
    assert pools["validation"] == [PLAIN]
    assert (await repo.pools("en"))["emotions"]["sad"] == [
        "An English line for the same axis, long enough to pass."
    ]
    assert (await repo.pools("ja")) == {"emotions": {}, "validation": []}
    catalog = await repo.catalog()
    assert [(row["language"], row["emotion_lines"], row["emotion_enabled"]) for row in catalog] == [
        ("en", 1, 1),
        ("ko", 3, 2),
    ]


async def test_seed_is_idempotent_and_the_service_sees_the_pool(database: Database) -> None:
    repo = EmotionScriptsRepository(database)
    config = validate_script_seed(
        json.loads((EMOTION_SCRIPT_SEED_DIR / "ko.json").read_text(encoding="utf-8")),
        file="ko.json",
    )
    bundle = ScriptSeedBundle("ko.json", config)
    (first,) = await seed_emotion_script_bundles(database, [bundle])
    (second,) = await seed_emotion_script_bundles(database, [bundle])
    assert (first["inserted"], first["verified"]) == (71, 0)
    assert (second["inserted"], second["verified"]) == (0, 71)

    pools = await repo.pools("ko")
    assert [len(pools["emotions"][emotion]) for emotion in EMOTION_IDS] == [9] * 7
    assert all(pools["emotions"][emotion][0].startswith("[") for emotion in EMOTION_IDS)
    assert len(pools["validation"]) == 5
    assert "design" not in pools and len(await repo.design_scripts("ko")) == 3

    listed = await service.list_lines(repo, "ko")
    assert len(listed) == 71 and sum(1 for row in listed if row["tagged"]) == 63
    # An admin edit that collides with a held-out line is refused by the service, not the DB.
    with pytest.raises(ApiError, match="held-out-overlap"):
        await service.create_line(
            repo,
            {"language": "ko", "kind": "emotion", "emotion": "sad", "text": pools["validation"][0]},
        )

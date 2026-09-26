"""Seed loader verify-or-insert logic with a scripted executor (no Postgres)."""

import copy
import json
from typing import Any

import pytest

from app.db.voice_seeds import SeedBundle, VoiceSeedConflict, seed_voice_bundles
from app.domain.voice.seed import seed_publish_payload
from app.resources import VOICE_SEED_DIR
from tests.fakes import FakeExecutor


def bundle(name: str = "1ai.json") -> SeedBundle:
    return SeedBundle(name, json.loads((VOICE_SEED_DIR / name).read_text(encoding="utf-8")))


def existing_rows(config: dict[str, Any]) -> FakeExecutor:
    """Rows as the database would return them for an already-seeded voice."""

    publication = config["publication"]
    baseline = config["baseline"]
    emotions = {entry["emotion"]: entry for entry in config["emotions"]}

    def emotion_row(_sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        entry = emotions[params["emotion"]]
        row = {key: entry[key] for key in ("id", "emotion", "display_name", "voice_description")}
        row.update({key: entry[key] for key in ("labels", "best_for", "avoid_for", "default_cues")})
        return [{**row, "voice_id": config["voice_id"], "prosody": entry.get("prosody")}]

    def model_row(_sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        entry = next(e for e in config["emotions"] if e["id"] == params["emotion_id"])
        model = entry["model"]
        return [
            {
                "id": model["id"],
                "voice_id": config["voice_id"],
                "voice_emotion_id": entry["id"],
                "baseline_id": baseline["id"],
                "version": model["version"],
                "provider": "fish",
                "provider_reference_id": model["provider_reference_id"],
                "review_status": "approved",
                "active": True,
            }
        ]

    return (
        FakeExecutor()
        .on(
            r"^select id,name,language,publication_status",
            [
                {
                    "id": config["voice_id"],
                    "name": config["name"],
                    "language": config["language"],
                    "publication_status": "active",
                    "published_version": publication["version"],
                    "published_voice_version_id": publication["voice_version_id"],
                }
            ],
        )
        .on(
            r"^select id,voice_id,version,provider,provider_reference_id from voice_baselines",
            [
                {
                    "id": baseline["id"],
                    "voice_id": config["voice_id"],
                    "version": baseline["version"],
                    "provider": "fish",
                    "provider_reference_id": baseline["provider_reference_id"],
                }
            ],
        )
        .on(r"from voice_emotions where", emotion_row)
        .on(r"from voice_emotion_models where", model_row)
        .on(
            r"from voice_publications where",
            [
                {
                    "id": publication["id"],
                    "voice_id": config["voice_id"],
                    "baseline_id": baseline["id"],
                    "status": "published",
                    "version": publication["version"],
                    "voice_version_id": publication["voice_version_id"],
                }
            ],
        )
    )


async def test_empty_ledger_gets_every_row_inserted_in_one_transaction() -> None:
    db = FakeExecutor()
    seed = bundle()
    (result,) = await seed_voice_bundles(db, [seed])  # type: ignore[arg-type]

    assert result == {
        "id": seed.config["voice_id"],
        "name": "1-ai",
        "version": 1,
        "emotions": 7,
        "created": True,
    }
    assert db.transactions == 1
    inserts = [sql.split(" ")[2] for sql in db.sql() if sql.startswith("insert")]
    assert inserts == ["voices", "voice_baselines"] + [
        "voice_emotions",
        "voice_emotion_models",
    ] * 7 + ["voice_publications"]
    ((_, publication),) = db.matching(r"^insert into voice_publications")
    assert json.loads(publication["payload"]) == seed_publish_payload(seed.config)
    assert json.loads(publication["response"])["source"] == "seed"
    ((_, voice),) = db.matching(r"^insert into voices")
    assert json.loads(voice["provenance"]) == {"source": "seed-bundle", "file": "1ai.json"}
    emotion_insert = db.matching(r"^insert into voice_emotions")[0][1]
    assert isinstance(emotion_insert["labels"], list)


async def test_matching_rows_are_verified_not_rewritten() -> None:
    seed = bundle()
    db = existing_rows(seed.config)
    (result,) = await seed_voice_bundles(db, [seed])  # type: ignore[arg-type]
    assert result["created"] is False
    assert [sql for sql in db.sql() if not sql.startswith("select")] == []


@pytest.mark.parametrize(
    ("mutate", "label"),
    [
        (
            lambda c: c["baseline"].update(provider_reference_id="changed"),
            "1ai.json:baseline.provider_reference_id",
        ),
        (lambda c: c["emotions"][0]["labels"].reverse(), "1ai.json:neutral:emotion.labels"),
        (lambda c: c["publication"].update(version=2), "1ai.json:voice.published_version"),
        # 다른 언어면 다른 Voice 다 — 같은 UUID 에 다른 언어를 seed 하면 충돌이다.
        (lambda c: c.update(language="en"), "1ai.json:voice.language"),
    ],
)
async def test_differing_rows_raise_a_conflict_and_roll_back(mutate: Any, label: str) -> None:
    seed = bundle()
    db = existing_rows(copy.deepcopy(seed.config))
    mutate(seed.config)
    with pytest.raises(VoiceSeedConflict) as raised:
        await seed_voice_bundles(db, [seed])  # type: ignore[arg-type]
    assert str(raised.value).startswith(f"voice seed conflict: {label}: DB=")
    assert raised.value.code == "voice_seed_conflict"
    assert db.rolled_back == 1


async def test_conflict_message_uses_json_values() -> None:
    seed = bundle()
    db = existing_rows(copy.deepcopy(seed.config))
    seed.config["baseline"]["provider_reference_id"] = "changed"
    with pytest.raises(VoiceSeedConflict) as raised:
        await seed_voice_bundles(db, [seed])  # type: ignore[arg-type]
    assert str(raised.value).endswith('seed="changed"')

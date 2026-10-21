"""Load the backoffice voice ledger seed (port of ``backoffice/backend/store/pg-voice-seeds.mjs``).

voice → baseline → emotion definitions → approved emotion models → publication record. Each row is
looked up by id (or its natural key): present rows are verified, missing rows inserted. A present
row that differs from the seed is never overwritten — it raises, and because every bundle runs in
ONE transaction nothing is left behind.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.db.params import json_param
from app.db.session import Executor, Query
from app.domain.js_values import coalesce, json_stringify, strict_deep_equal
from app.domain.voice.seed import seed_publish_payload


class VoiceSeedConflict(Exception):
    code = "voice_seed_conflict"

    def __init__(self, detail: str) -> None:
        super().__init__(f"voice seed conflict: {detail}")


@dataclass(frozen=True)
class SeedBundle:
    file: str
    config: dict[str, Any]


def _json_for_message(value: Any) -> str:
    return json_stringify(value)


def assert_fields(row: Mapping[str, Any], expected: Mapping[str, Any], label: str) -> None:
    for field, value in expected.items():
        if not strict_deep_equal(row.get(field), value):
            raise VoiceSeedConflict(
                f"{label}.{field}: DB={_json_for_message(row.get(field))}, "
                f"seed={_json_for_message(value)}"
            )


async def _ensure(
    tx: Query,
    *,
    label: str,
    select: str,
    params: Mapping[str, Any],
    expected: Mapping[str, Any],
    insert: str,
    insert_params: Mapping[str, Any],
) -> bool:
    """Verify the row found by ``select`` or run ``insert``. True when the row was created."""

    rows = await tx(select, params)
    if rows:
        assert_fields(rows[0], expected, label)
        return False
    await tx(insert, insert_params)
    return True


def _provider(value: Any) -> Any:
    return coalesce(value, "fish")


async def _fill_blank(tx: Query, table: str, row_id: Any, values: Mapping[str, Any]) -> None:
    """``col = coalesce(col, :value)`` for the values the seed carries; none carried, no write."""

    present = {key: value for key, value in values.items() if value is not None}
    if not present:
        return
    sets = ",".join(f"{key}=coalesce({key},:{key})" for key in present)
    blank = " or ".join(f"{key} is null" for key in present)
    await tx(f"update {table} set {sets} where id=:id and ({blank})", {"id": row_id, **present})


async def seed_voice(tx: Query, bundle: SeedBundle) -> dict[str, Any]:
    file, config = bundle.file, bundle.config
    voice_id = config["voice_id"]
    baseline = config["baseline"]
    publication = config["publication"]

    def label(part: str) -> str:
        return f"{file}:{part}"

    created = await _ensure(
        tx,
        label=label("voice"),
        select="select id,name,language,publication_status,published_version,"
        "published_voice_version_id from voices where id=:id or name=:name for update",
        params={"id": voice_id, "name": config["name"]},
        expected={
            "id": voice_id,
            "name": config["name"],
            # 다른 언어면 다른 Voice 다 — seed 와 다르면 덮어쓰지 않고 충돌이다.
            "language": config["language"],
            "published_version": publication["version"],
            "published_voice_version_id": publication["voice_version_id"],
        },
        insert="insert into voices (id,name,language,publication_status,published_version,"
        "published_voice_version_id,published_at,provenance,created_by) "
        "values (:id,:name,:language,'active',:version,:voice_version_id,now(),:provenance,'seed')",
        insert_params={
            "id": voice_id,
            "name": config["name"],
            "language": config["language"],
            "version": publication["version"],
            "voice_version_id": publication["voice_version_id"],
            "provenance": json_param({"source": "seed-bundle", "file": file}),
        },
    )

    await _ensure(
        tx,
        label=label("baseline"),
        select="select id,voice_id,version,provider,provider_reference_id from voice_baselines "
        "where id=:id or (voice_id=:voice_id and version=:version) for update",
        params={"id": baseline["id"], "voice_id": voice_id, "version": baseline["version"]},
        expected={
            "id": baseline["id"],
            "voice_id": voice_id,
            "version": baseline["version"],
            "provider": _provider(baseline.get("provider")),
            "provider_reference_id": baseline["provider_reference_id"],
        },
        insert="insert into voice_baselines (id,voice_id,version,provider,provider_reference_id,"
        "title,provenance,status,registered_by) "
        "values (:id,:voice_id,:version,:provider,:provider_reference_id,:title,:provenance,"
        "'validated','seed')",
        insert_params={
            "id": baseline["id"],
            "voice_id": voice_id,
            "version": baseline["version"],
            "provider": _provider(baseline.get("provider")),
            "provider_reference_id": baseline["provider_reference_id"],
            "title": baseline.get("title"),
            "provenance": json_param({"source": "seed-bundle", "file": file}),
        },
    )

    # 사람이 알아보는 말(서비스 이름·묘사, baseline 의 Fish 이름·묘사)은 검증하지 않고
    # 비어 있을 때만
    # 채운다 — 컬럼이 생기기 전에 적재된 원장도 채우고, 화면에서 고친 값은 덮지 않는다(제품 seed 와
    # 같은 규칙). seed 가 값을 싣지 않으면 아무것도 쓰지 않는다.
    await _fill_blank(
        tx, "voices", voice_id,
        {"display_name": config.get("display_name"), "description": config.get("description")},
    )
    await _fill_blank(
        tx, "voice_baselines", baseline["id"],
        {
            "provider_title": baseline.get("provider_title"),
            "provider_description": baseline.get("provider_description"),
        },
    )

    for entry in config["emotions"]:
        emotion = entry["emotion"]
        model = entry["model"]
        await _ensure(
            tx,
            label=label(f"{emotion}:emotion"),
            select="select id,voice_id,emotion,display_name,voice_description,labels,best_for,"
            "avoid_for,default_cues,prosody from voice_emotions "
            "where id=:id or (voice_id=:voice_id and emotion=:emotion) for update",
            params={"id": entry["id"], "voice_id": voice_id, "emotion": emotion},
            expected={
                "id": entry["id"],
                "voice_id": voice_id,
                "emotion": emotion,
                "display_name": entry["display_name"],
                "voice_description": entry["voice_description"],
                "labels": entry["labels"],
                "best_for": entry["best_for"],
                "avoid_for": entry["avoid_for"],
                "default_cues": entry["default_cues"],
                "prosody": entry.get("prosody"),
            },
            insert="insert into voice_emotions (id,voice_id,emotion,display_name,voice_description,"
            "labels,best_for,avoid_for,default_cues,prosody) "
            "values (:id,:voice_id,:emotion,:display_name,:voice_description,:labels,:best_for,"
            ":avoid_for,:default_cues,:prosody)",
            insert_params={
                "id": entry["id"],
                "voice_id": voice_id,
                "emotion": emotion,
                "display_name": entry["display_name"],
                "voice_description": entry["voice_description"],
                "labels": entry["labels"],
                "best_for": entry["best_for"],
                "avoid_for": entry["avoid_for"],
                "default_cues": entry["default_cues"],
                "prosody": json_param(entry.get("prosody")),
            },
        )
        await _ensure(
            tx,
            label=label(f"{emotion}:model"),
            select="select id,voice_id,voice_emotion_id,baseline_id,version,provider,"
            "provider_reference_id,review_status,active from voice_emotion_models "
            "where id=:id or (voice_emotion_id=:emotion_id and version=:version) for update",
            params={"id": model["id"], "emotion_id": entry["id"], "version": model["version"]},
            expected={
                "id": model["id"],
                "voice_id": voice_id,
                "voice_emotion_id": entry["id"],
                "baseline_id": baseline["id"],
                "version": model["version"],
                "provider": _provider(model.get("provider")),
                "provider_reference_id": model["provider_reference_id"],
                "review_status": "approved",
                "active": True,
            },
            insert="insert into voice_emotion_models (id,voice_id,voice_emotion_id,baseline_id,"
            "version,provider,provider_reference_id,title,review_status,reviewed_by,reviewed_at,"
            "active,provenance) values (:id,:voice_id,:emotion_id,:baseline_id,:version,:provider,"
            ":provider_reference_id,:title,'approved','seed',now(),true,:provenance)",
            insert_params={
                "id": model["id"],
                "voice_id": voice_id,
                "emotion_id": entry["id"],
                "baseline_id": baseline["id"],
                "version": model["version"],
                "provider": _provider(model.get("provider")),
                "provider_reference_id": model["provider_reference_id"],
                "title": model.get("title"),
                "provenance": json_param(
                    {"source": "seed-bundle", "file": file, "emotion": emotion}
                ),
            },
        )

    await _ensure(
        tx,
        label=label("publication"),
        select="select id,voice_id,baseline_id,status,version,voice_version_id "
        "from voice_publications "
        "where id=:id or (voice_id=:voice_id and version=:version) for update",
        params={"id": publication["id"], "voice_id": voice_id, "version": publication["version"]},
        expected={
            "id": publication["id"],
            "voice_id": voice_id,
            "baseline_id": baseline["id"],
            "status": "published",
            "version": publication["version"],
            "voice_version_id": publication["voice_version_id"],
        },
        insert="insert into voice_publications (id,voice_id,draft_id,baseline_id,status,version,"
        "voice_version_id,payload,response,published_by,published_at) "
        "values (:id,:voice_id,null,:baseline_id,'published',:version,:voice_version_id,:payload,"
        ":response,'seed',now())",
        insert_params={
            "id": publication["id"],
            "voice_id": voice_id,
            "baseline_id": baseline["id"],
            "version": publication["version"],
            "voice_version_id": publication["voice_version_id"],
            "payload": json_param(seed_publish_payload(config)),
            "response": json_param(
                {"source": "seed", "note": "voice-svc seed 가 같은 UUID 로 만든 발행본"}
            ),
        },
    )

    return {
        "id": voice_id,
        "name": config["name"],
        "version": publication["version"],
        "emotions": len(config["emotions"]),
        "created": created,
    }


async def seed_voice_bundles(db: Executor, bundles: Sequence[SeedBundle]) -> list[dict[str, Any]]:
    """Load every bundle in one transaction; any conflict rolls back everything."""

    async def work(tx: Query) -> list[dict[str, Any]]:
        return [await seed_voice(tx, bundle) for bundle in bundles]

    return await db.transaction(work)

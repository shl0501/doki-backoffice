"""``migrate-storage``: copy backoffice-owned PostgreSQL rows and S3 objects to a new home.

Port of ``commands/migrate-storage.mjs``. Copies the rows of :data:`TABLES` and the ``runs/*`` and
``generation-jobs/*`` objects from the source database/bucket to the target. Objects owned by the
product API (``audio_asset_id``) are not copied.

Environment (read from the process environment only, like the legacy command; no ``.env``):
  required: SOURCE_DATABASE_URL · SOURCE_S3_BUCKET · TARGET_DATABASE_URL · TARGET_S3_BUCKET
  optional, per SOURCE_/TARGET_: _S3_ENDPOINT · _S3_REGION (default us-east-1) · _S3_ACCESS_KEY_ID ·
    _S3_SECRET_ACCESS_KEY (required once ACCESS_KEY_ID is given) · _S3_FORCE_PATH_STYLE ("true")

Modes:
  (default)      dry-run: writes nothing; reports source row counts per table and the object count.
  --execute      copies objects, copies the tables in one transaction, then verifies.
  --verify-only  writes nothing; compares row counts and target object presence/size.
  Both flags together are refused.

Safety: source and target DATABASE_URL must differ; identical endpoint AND bucket is refused;
``--execute`` requires every target table in :data:`TABLES` to be empty (apply the schema first).
Object copy can be re-run: a target object of the same size is skipped, a different size aborts.
"""

import math
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.config import DEFAULT_S3_REGION, database_url_password
from app.db.session import to_asyncpg_dsn
from app.domain.js_values import json_stringify
from app.storage.object_store import S3Config, build_s3_client, is_missing_object

# Copy order (parents before children). Hand-maintained: add new schema tables here too.
TABLES = [
    "runs",
    "run_lines",
    "run_blind_mappings",
    "run_calls",
    "run_outputs",
    "run_evaluations",
    "run_speaker_scores",
    "run_prosody_segments",
    "generation_jobs",
    "generation_runners",
    "emotion_script_lines",
    # Voice ledger in FK order.
    "voices",
    "voice_baselines",
    "voice_emotions",
    "voice_emotion_models",
    "voice_drafts",
    "voice_draft_emotions",
    "voice_publications",
]

# Listening assets have no DB row; the bucket is listed under this prefix instead.
GENERATION_JOB_PREFIX = "generation-jobs/"
# json and jsonb type OIDs.
JSON_TYPE_OIDS = frozenset({114, 3802})
DEFAULT_CONTENT_TYPE = "application/octet-stream"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")

Connect = Callable[[str], Awaitable[Any]]
ClientFactory = Callable[[S3Config], Any]


class MigrationError(Exception):
    def __init__(self, message: str, verification: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.verification = verification


def migration_mode(argv: Sequence[str]) -> str:
    flags = set(argv)
    if "--execute" in flags and "--verify-only" in flags:
        raise MigrationError("--execute와 --verify-only는 함께 사용할 수 없습니다.")
    if "--execute" in flags:
        return "execute"
    return "verify" if "--verify-only" in flags else "dry-run"


def _number(value: Any) -> Any:
    """``Number(value)``."""

    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int | float):
        return value
    text = str(value).strip()
    if not text:
        return 0
    try:
        number = float(text)
    except ValueError:
        return math.nan
    return int(number) if number.is_integer() else number


def merge_object_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate object rows by key; the same key with two different sizes aborts."""

    objects: dict[str, Any] = {}
    for row in rows:
        key = row.get("object_key")
        if not key:
            continue
        raw = row.get("bytes")
        size = None if raw is None else _number(raw)
        previous = objects.get(key)
        if previous is not None and size is not None and previous != size:
            raise MigrationError(f"같은 object_key에 서로 다른 크기가 기록되어 있습니다: {key}")
        objects[key] = previous if previous is not None else size
    return [{"key": key, "bytes": size} for key, size in sorted(objects.items())]


def encode_column(value: Any, is_json: bool) -> Any:
    """Bind value for a copied column.

    asyncpg (without custom codecs) already returns json/jsonb as JSON text, which is passed
    through; a decoded value is serialized back to JSON so it is never sent as a PostgreSQL array
    literal (the reason the legacy ``encodeColumn`` existed).
    """

    if value is None or not is_json or isinstance(value, str):
        return value
    return json_stringify(value)


def quoted(identifier: str) -> str:
    if _IDENTIFIER.fullmatch(identifier) is None:
        raise MigrationError(f"안전하지 않은 SQL 식별자: {identifier}")
    return f'"{identifier}"'


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise MigrationError(f"{name}이 없습니다.")
    return value


def storage_config(env: Mapping[str, str], prefix: str) -> S3Config:
    def get(name: str) -> str | None:
        return env.get(f"{prefix}_{name}")

    bucket = _required(env, f"{prefix}_S3_BUCKET")
    access_key_id = get("S3_ACCESS_KEY_ID") or None
    return S3Config(
        bucket=bucket,
        region=get("S3_REGION") or DEFAULT_S3_REGION,
        endpoint=get("S3_ENDPOINT") or None,
        force_path_style=get("S3_FORCE_PATH_STYLE") == "true",
        access_key_id=access_key_id,
        secret_access_key=(
            _required(env, f"{prefix}_S3_SECRET_ACCESS_KEY") if access_key_id else None
        ),
    )


@dataclass(frozen=True)
class MigrationPlan:
    mode: str
    source_database_url: str = field(repr=False)
    target_database_url: str = field(repr=False)
    source: S3Config
    target: S3Config


def plan_migration(env: Mapping[str, str], argv: Sequence[str]) -> MigrationPlan:
    """All safety checks that need no connection."""

    mode = migration_mode(argv)
    source_url = _required(env, "SOURCE_DATABASE_URL")
    target_url = _required(env, "TARGET_DATABASE_URL")
    if source_url == target_url:
        raise MigrationError("소스와 대상 DATABASE_URL이 같습니다.")
    source = storage_config(env, "SOURCE")
    target = storage_config(env, "TARGET")
    if (source.endpoint or "") == (target.endpoint or "") and source.bucket == target.bucket:
        raise MigrationError("소스와 대상 S3 버킷이 같습니다.")
    return MigrationPlan(mode, source_url, target_url, source, target)


def migration_secret_values(env: Mapping[str, str]) -> list[str]:
    values: list[str] = []
    for prefix in ("SOURCE", "TARGET"):
        url = env.get(f"{prefix}_DATABASE_URL")
        for value in (
            url,
            database_url_password(url),
            env.get(f"{prefix}_S3_ACCESS_KEY_ID"),
            env.get(f"{prefix}_S3_SECRET_ACCESS_KEY"),
        ):
            if value:
                values.append(value)
    return values


async def table_counts(conn: Any) -> dict[str, int]:
    return {
        table: await conn.fetchval(f"select count(*)::int as count from {quoted(table)}")
        for table in TABLES
    }


def list_prefix(client: Any, bucket: str, prefix: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        request: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            request["ContinuationToken"] = token
        page = client.list_objects_v2(**request)
        for item in page.get("Contents") or []:
            rows.append({"object_key": item["Key"], "bytes": item.get("Size")})
        token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
        if not token:
            return rows


async def object_manifest(conn: Any, client: Any, bucket: str) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        "select object_key, bytes from run_calls where object_key is not null "
        "union all select object_key, bytes from run_outputs where object_key is not null"
    )
    assets = list_prefix(client, bucket, GENERATION_JOB_PREFIX)
    return merge_object_rows([dict(row) for row in rows] + assets)


def head_object(client: Any, bucket: str, key: str) -> dict[str, Any] | None:
    try:
        result = client.head_object(Bucket=bucket, Key=key)
    except Exception as error:
        if is_missing_object(error):
            return None
        raise
    return {
        "bytes": _number(result.get("ContentLength")),
        "content_type": result.get("ContentType") or DEFAULT_CONTENT_TYPE,
    }


def copy_objects(
    source_client: Any,
    target_client: Any,
    source: S3Config,
    target: S3Config,
    objects: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    copied = skipped = 0
    for item in objects:
        key = item["key"]
        source_head = head_object(source_client, source.bucket, key)
        if source_head is None:
            raise MigrationError(f"소스 객체가 없습니다: {key}")
        if item["bytes"] is not None and source_head["bytes"] != item["bytes"]:
            raise MigrationError(f"DB와 S3의 객체 크기가 다릅니다: {key}")
        target_head = head_object(target_client, target.bucket, key)
        if target_head is not None:
            if target_head["bytes"] != source_head["bytes"]:
                raise MigrationError(f"대상 객체의 크기가 다릅니다: {key}")
            skipped += 1
            continue
        body = source_client.get_object(Bucket=source.bucket, Key=key)["Body"]
        try:
            # Managed transfer streams the non-seekable body (multipart above the part size).
            target_client.upload_fileobj(
                body, target.bucket, key, ExtraArgs={"ContentType": source_head["content_type"]}
            )
        finally:
            body.close()
        copied += 1
    return {"copied": copied, "skipped": skipped}


async def copy_tables(source: Any, target: Any) -> None:
    target_counts = await table_counts(target)
    occupied = [table for table, count in target_counts.items() if count > 0]
    if occupied:
        raise MigrationError(f"대상 DB가 비어 있지 않습니다: {', '.join(occupied)}")

    source_tx = source.transaction(isolation="repeatable_read", readonly=True)
    target_tx = target.transaction()
    await source_tx.start()
    await target_tx.start()
    try:
        for table in TABLES:
            statement = await source.prepare(f"select * from {quoted(table)}")
            rows = await statement.fetch()
            if not rows:
                continue
            attributes = statement.get_attributes()
            columns = [attribute.name for attribute in attributes]
            json_columns = {a.name for a in attributes if a.type.oid in JSON_TYPE_OIDS}
            placeholders = ",".join(f"${index + 1}" for index in range(len(columns)))
            sql = (
                f"insert into {quoted(table)} ({','.join(quoted(c) for c in columns)}) "
                f"values ({placeholders})"
            )
            await target.executemany(
                sql,
                [tuple(encode_column(row[c], c in json_columns) for c in columns) for row in rows],
            )
        await target_tx.commit()
        await source_tx.commit()
    except BaseException:
        for tx in (target_tx, source_tx):
            try:
                await tx.rollback()
            except Exception:  # noqa: BLE001 - best effort, like Promise.allSettled
                pass
        raise


async def verify(
    source_db: Any,
    target_db: Any,
    target_client: Any,
    target: S3Config,
    objects: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    source_counts = await table_counts(source_db)
    target_counts = await table_counts(target_db)
    table_mismatches = [table for table in TABLES if source_counts[table] != target_counts[table]]
    missing: list[str] = []
    size_mismatches: list[str] = []
    for item in objects:
        head = head_object(target_client, target.bucket, item["key"])
        if head is None:
            missing.append(item["key"])
        elif item["bytes"] is not None and head["bytes"] != item["bytes"]:
            size_mismatches.append(item["key"])
    return {
        "ok": not table_mismatches and not missing and not size_mismatches,
        "sourceCounts": source_counts,
        "targetCounts": target_counts,
        "tableMismatches": table_mismatches,
        "objects": {
            "expected": len(objects),
            "missing": missing,
            "sizeMismatches": size_mismatches,
        },
    }


async def _asyncpg_connect(dsn: str) -> Any:
    import asyncpg

    return await asyncpg.connect(dsn)


def _close_client(client: Any) -> None:
    try:
        client.close()
    except Exception:  # noqa: BLE001 - shutdown is best effort
        pass


async def run_migration(
    env: Mapping[str, str],
    argv: Sequence[str],
    *,
    connect: Connect = _asyncpg_connect,
    client_factory: ClientFactory = build_s3_client,
) -> dict[str, Any]:
    plan = plan_migration(env, argv)
    source_client = client_factory(plan.source)
    target_client = client_factory(plan.target)
    try:
        source_db = await connect(to_asyncpg_dsn(plan.source_database_url))
        try:
            target_db = await connect(to_asyncpg_dsn(plan.target_database_url))
            try:
                objects = await object_manifest(source_db, source_client, plan.source.bucket)
                source_counts = await table_counts(source_db)
                if plan.mode == "dry-run":
                    return {
                        "mode": plan.mode,
                        "sourceCounts": source_counts,
                        "objects": len(objects),
                        "writes": False,
                    }
                object_copy = None
                if plan.mode == "execute":
                    object_copy = copy_objects(
                        source_client, target_client, plan.source, plan.target, objects
                    )
                    await copy_tables(source_db, target_db)
                verification = await verify(
                    source_db, target_db, target_client, plan.target, objects
                )
                if not verification["ok"]:
                    raise MigrationError("마이그레이션 검증에 실패했습니다.", verification)
                return {"mode": plan.mode, "objectCopy": object_copy, **verification}
            finally:
                await target_db.close()
        finally:
            await source_db.close()
    finally:
        _close_client(source_client)
        _close_client(target_client)

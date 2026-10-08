"""제품 migration·publisher와 Backoffice locale overlay의 실제 PostgreSQL 계약."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path

import asyncpg
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.publisher import OverlayPublisher
from app.db.schema import release_chapters, release_characters
from app.domain.authoring import DocumentKey
from app.services.revisions import RevisionDocument
from app.services.validation import canonical_digest, validate_snapshot
from scripts.import_git_authoring import _initial_revision
from scripts.prepare_locale_authoring import prepare
from tests.pg_safety import require_destructive_test_database
from tests.test_localized_authoring import hindi_revision

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]


async def test_real_runtime_migrations_and_existing_three_locales_accept_hindi_overlay(tmp_path):
    raw = os.environ.get("RQC_TEST_DATABASE_URL")
    runtime = os.environ.get("RQC_RUNTIME_REPO")
    if not raw or not runtime:
        pytest.skip("RQC_TEST_DATABASE_URL and RQC_RUNTIME_REPO are required")
    parent_engine = create_async_engine(raw)
    await require_destructive_test_database(raw, parent_engine)
    await parent_engine.dispose()
    parsed = make_url(raw)
    admin = await asyncpg.connect(
        host=parsed.host,
        port=parsed.port,
        user=parsed.username,
        password=parsed.password,
        database="postgres",
    )
    database = "rqc_test_bo_runtime_" + uuid.uuid4().hex[:12]
    await admin.execute("CREATE DATABASE " + database)
    async_url = parsed.set(database=database)
    sync_url = async_url.set(drivername="postgresql+psycopg")
    secret_url = sync_url.render_as_string(hide_password=False)
    environment = {
        **os.environ,
        "RQC_ENV": "test",
        "RQC_DATABASE_URL": secret_url,
        "RQC_MIGRATION_DATABASE_URL": secret_url,
        "RQC_CONTENT_DATABASE_URL": secret_url,
    }
    engine = create_async_engine(async_url)
    try:
        migration = subprocess.run(
            ["uv", "run", "alembic", "upgrade", "head"],
            cwd=runtime,
            env=environment,
            capture_output=True,
            text=True,
        )
        assert migration.returncode == 0, "runtime migration failed on disposable database"
        async with engine.connect() as connection:
            assert (
                await connection.scalar(sa.text("SELECT version_num FROM alembic_version"))
                == "0028_authoring_project_locale"
            )
        actual_data = Path(runtime) / "data"
        baseline = tmp_path / "data"
        shutil.copytree(actual_data, baseline)
        pointers = baseline / "pointers" / "content-pointers-v2.json"
        manifest = json.loads(pointers.read_text())
        manifest["pointers"] = [p for p in manifest["pointers"] if p.get("locale", "ko") != "hi"]
        pointers.write_text(json.dumps(manifest))
        environment["RQC_BO_BASELINE_DATA"] = str(baseline)
        baseline_code = """
import json, os
from pathlib import Path
import sqlalchemy as sa
from relationship_quest_chat.content_cli.publish import publish
engine = sa.create_engine(os.environ['RQC_CONTENT_DATABASE_URL'])
r = publish(data_dir=Path(os.environ['RQC_BO_BASELINE_DATA']), engine=engine)
print(json.dumps({'releaseId':r.release_id}))
engine.dispose()
"""
        baseline_result = subprocess.run(
            ["uv", "run", "python", "-c", baseline_code],
            cwd=runtime,
            env=environment,
            capture_output=True,
            text=True,
        )
        assert baseline_result.returncode == 0, "runtime baseline publication failed"
        head = json.loads(baseline_result.stdout)["releaseId"]
        async with engine.connect() as connection:
            before_characters = (
                (await connection.execute(sa.select(release_characters))).mappings().all()
            )
            before_chapters = (
                (await connection.execute(sa.select(release_chapters))).mappings().all()
            )
        assert {r["locale"] for r in before_characters} == {"ko", "en", "ja"}
        publisher = OverlayPublisher(engine)
        for slug in ("han-somin", "lee-haeun", "lee-seoyeon", "park-sera", "seo-jian"):
            _, ledger = hindi_revision(slug)
            bundle = prepare(actual_data, "hi", ledger, 1)
            documents = tuple(
                RevisionDocument(
                    DocumentKey(d["documentType"], d["documentKey"]),
                    d["body"],
                    canonical_digest(d["body"]),
                )
                for d in bundle["documents"]
            )
            candidate = _initial_revision(documents, ledger)
            report = validate_snapshot(candidate, ledger)
            candidate = replace(
                candidate, validation_state="VALIDATED", validation_report=report.to_dict()
            )
            plan = await publisher.plan(candidate, head)
            result = await publisher.publish(
                candidate, head, "disposable-rehearsal", planned_manifest_hash=plan.manifest_hash
            )
            assert (await publisher.verify(result.release_id, result.manifest_hash)).passed
            head = result.release_id
        async with engine.connect() as connection:
            for table, before in (
                (release_characters, before_characters),
                (release_chapters, before_chapters),
            ):
                after = (
                    (
                        await connection.execute(
                            sa.select(table).where(
                                table.c.release_id == head, table.c.locale != "hi"
                            )
                        )
                    )
                    .mappings()
                    .all()
                )

                def without_release(rows):
                    return sorted(
                        (
                            tuple(sorted((k, v) for k, v in row.items() if k != "release_id"))
                            for row in rows
                        ),
                        key=str,
                    )

                assert without_release(after) == without_release(before)
        environment["RQC_BO_ACTUAL_DATA"] = str(actual_data)
        verify_code = """
import json, os
from pathlib import Path
import sqlalchemy as sa
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import verify
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_releases, content_release_head,
)
engine = sa.create_engine(os.environ['RQC_CONTENT_DATABASE_URL'])
data = Path(os.environ['RQC_BO_ACTUAL_DATA'])
compiled = AggregateCompiler(data).compile(
    load_data_tree(data), GenerationModelConfigSelection.application_policy(),
)
with engine.connect() as conn:
    stored = conn.execute(
        sa.select(content_releases.c.manifest_hash).join(
            content_release_head, content_release_head.c.release_id == content_releases.c.id,
        )
    ).scalar_one()
print(json.dumps({
    'driftCount': len(verify(data_dir=data, engine=engine)),
    'manifestMatches': stored == compiled.manifest_hash,
}))
engine.dispose()
"""
        checked = subprocess.run(
            ["uv", "run", "python", "-c", verify_code],
            cwd=runtime,
            env=environment,
            capture_output=True,
            text=True,
        )
        assert checked.returncode == 0, "runtime verification failed"
        assert json.loads(checked.stdout) == {"driftCount": 0, "manifestMatches": True}
    finally:
        await engine.dispose()
        await admin.execute("DROP DATABASE " + database + " WITH (FORCE)")
        await admin.close()

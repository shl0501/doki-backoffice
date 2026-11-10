"""db-apply, seed-voices and migrate-storage without a database or S3."""

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pytest

from app import cli
from app.commands import db_apply, migrate_storage, seed_voices
from app.commands.migrate_storage import (
    GENERATION_JOB_PREFIX,
    TABLES,
    MigrationError,
    encode_column,
    merge_object_rows,
    migration_mode,
    plan_migration,
    run_migration,
)
from app.config import Settings
from app.db.voice_seeds import VoiceSeedConflict
from app.resources import SCHEMA_DIR, VOICE_SEED_DIR

# SHA-256 of the Node-era originals at commit 3721603 — backend/database/{schema,seed-data/voices}/,
# deleted by Task 7 after this table was taken from them. Task 2 copied the files byte for byte;
# this pins them so a later edit to the copies is a deliberate, visible change.
LEGACY_SCHEMA_SHA256 = {
    # 2026-09-25: emotion_script_lines — 감정 대본을 파일에서 DB 로(언어별). 새 파일이라 legacy
    # 원본은 없다. 2026-10-06: + 파일 끝 이행 절 — wistful(아쉬움) 축 은퇴, 그 축의 줄 삭제.
    "emotion-scripts.sql": "477907d152e8ee3022209ad4cc24219ea19ed046e7365d4a5b54255b8a117b03",
    "generation-jobs.sql": "d6395e331922df59654bbcb96ad8f902ccdb691a79f16270ce66c6ada4ee8345",
    "run-blind-mappings.sql": "2de69cee74a35d35a64b9c20c9097f3641a77a94eb6b32fafb2d096024f6f916",
    "run-calls.sql": "30f68d75224d7e6f5c6e933b2eb2b4432ed304f166a14418174e7cf78370bb17",
    "run-evaluations.sql": "f3ba1faeaef281db4c215a233248a9ee2bfd290b1c2d6e94aad63a44e69fd43e",
    "run-lines.sql": "1c226406d9d4cd25af7c19b61cd775de6472339b0f5761458c3d8eba5c214c52",
    "run-outputs.sql": "6cccdf6141ef7025bbb8aa7ff76cc026cd04b59ba2f86069f942e4c7046ad0d4",
    "run-prosody-segments.sql": "2d5085240f641869d35dfe08f2b4b9a3b31ada8ebbb572b9d35be403be113a63",
    "run-speaker-scores.sql": "7868389ebde1b9be163c7fbe8b93ae29bd3e395939cdf3f68919e6e29992af3c",
    "runs-blind.view.sql": "f78d6f57e9222d1ff56c5191d6c70bf33c5bf6cff862d4195ee7ad69adb28527",
    "runs.sql": "d0fc320f18b372cf062508d888617d6f76247deebfdd88d8769c2f93d9f3dd00",
    # 2026-09-22: + voice_designs (목소리 디자인 세션); 2026-09-25: + voices.language
    # (한 Voice 는 언어 하나, create 블록 + 파일 끝 이행 절); 2026-10-06: + 이행 절 —
    # wistful(아쉬움) 축 은퇴, 정의를 sad 에 합치고 지운다; 2026-10-22: + 사람이 알아보는 말
    # (voices.display_name·description, voice_baselines.provider_title·provider_description)
    # — the deliberate edits since the copy.
    "voice-ledger.sql": "3499ca6892320ac3a8216c2bca154889df520e191e28cd60c02e205332cfad68",
}
LEGACY_SEED_SHA256 = {
    # 2026-10-06: 다섯 파일 전부 — wistful(아쉬움) 축 은퇴. 그 정의의 labels·best_for 를 sad 뒤에
    # 붙이고 항목을 뺐다(감정 7 → 6, 제품 seed v4 와 같은 결과).
    # 2026-09-25: + "language": "ko" — 발행 몸통이 언어를 싣는다.
    "1ai.json": "0ed1d7df0960447b0f4b111cb1a272e695d3719999267673aa7e569df20aed4c",
    "3ai.json": "2e1972a447af77c02f9e1e2060b05c5ee5be1e13480824fd6f6dda558a65e13a",
    # 2026-09-26: 4-ai — 목소리 디자인으로 만든 첫 Voice(로컬 런 20260926-062148, 발행 v1).
    "4ai.json": "b9ebb64675db62f967ce6af5b5bfa924c32bdfa068a6f2693ae6ece8d20305da",
    # 2026-09-27: 1-en — 첫 영어 Voice(디자인 base + 영어 기본 감정 정의, 발행 v1).
    "1en.json": "a5a1091278af5f479ca2d58fd9100ba06066ebee181c2d43bb3b42b5e36e992b",
    # 2026-09-29: 1-ja — 첫 일본어 Voice(디자인 base + 일본어 기본 감정 정의, 발행 v1).
    "1ja.json": "2390eb92adbd9af89382b6e813e5065598b8dd782b170d098370ea46cb68a95d",
    # 2026-10-21: ko base 15개 — 생성 잡 없이 baseline 이 곧 neutral 하나(발행 v1).
    # 2026-10-22: + 서비스 이름·묘사, baseline 의 Fish 이름·묘사.
    "kof1.json": "f736c33257aedcaf21b1d4eab76cd7571703782eb6132170c6c6a539840ca39a",
    "kof2.json": "01361d3ea9b064bd77c4f9a7098f49e60e92f08215271c20d7c93e4c6c26e7af",
    "kof3.json": "e2130a152129be3dfd00ca4e21b230cd0238f7dc7c608c1ecc03554010b64267",
    "kof4.json": "f32d730dc1dfd1f847fbf1fdf4bc5d43fe3cb3f41e876487822b4222f2fbd195",
    "kof5.json": "c03ae9af4899cb8b7d09a606ca1c97eec24735cac44dfe851aea98d5afd76de4",
    "kof6.json": "ff0910c945e2bfc3f06fc92de57f3eb8ab9f9796ddfd7bf46be558ca55f982c9",
    "kof7.json": "1c853270c5a261a97662170f0ca1f6733d002825f8aeb23a73504905871b5e0d",
    "kof8.json": "9568d2c387b8b763ffaf7a68d092eec947e1fb79a1887210b45137fc56726898",
    "kof9.json": "efb7d5328f9013469caddb5476c341dee8ee809054d602ac4ba025cd338df708",
    "kof10.json": "cf0118126f63d56b003ce74eaf1821d30c00b2af6622e9f75f8d512d89a92570",
    # 2026-11-09: ko-F-11~14 — Fish 웹 voice-design base(발행 v1).
    "kof11.json": "e043b23f5158fad539cdd29329840cc6951067609faa3a63877d8dc8ba59a933",
    "kof12.json": "d3938e9523f089d03f718e446d33096644c100d43a2d33dcba51c62d5b8cb96c",
    "kof13.json": "de2d10924e3aa8442e2e5801b89e9e24512a8fb141e8ff17af8bf22838e7cede",
    "kof14.json": "ca9b1c4f60c9ba946aa4c36a6f546ca1a00bc7ef95cea76c0f8a0e064b393b0f",
    "kom1.json": "02951c37387b54d5eed7480d62c2e5b97dfa721a0ac912e32dc9a4c52d03e811",
    "kom2.json": "e0236b20465dffec782742be6b5332f11b09d22cf0fdc2e83e94606cded0f177",
    "kom3.json": "82f574367974cf682b103f0597ade5134108b372d2d4fcc996b0f79868a310e5",
    "kom4.json": "a5a7357662fdb1a06dfea6b9cb09f032782416b00e8328dd13ad093cc66663b3",
    "kom5.json": "66ec0342c939e03f2637dba7f7a42985f6983103f866a80ea9d8d76db586ee80",
}

# Order produced by the legacy apply-database.mjs (priority list, then localeCompare).
LEGACY_ORDER = [
    "runs.sql",
    "run-lines.sql",
    "run-blind-mappings.sql",
    "run-calls.sql",
    "run-outputs.sql",
    "emotion-scripts.sql",
    "generation-jobs.sql",
    "run-evaluations.sql",
    "run-prosody-segments.sql",
    "run-speaker-scores.sql",
    "runs-blind.view.sql",
    "voice-ledger.sql",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_copied_schema_and_seed_files_are_byte_identical() -> None:
    for expected, copied_dir, pattern in (
        (LEGACY_SCHEMA_SHA256, SCHEMA_DIR, "*.sql"),
        (LEGACY_SEED_SHA256, VOICE_SEED_DIR, "*.json"),
    ):
        copied = {path.name: sha256(path) for path in copied_dir.glob(pattern)}
        assert copied == expected


# ── db-apply ──────────────────────────────────────────────────────────────────


def test_schema_files_follow_the_legacy_order() -> None:
    assert [path.name for path in db_apply.schema_files()] == LEGACY_ORDER


class FakeConn:
    def __init__(self, fail_on: str | None = None) -> None:
        self.scripts: list[str] = []
        self.closed = False
        self.fail_on = fail_on

    async def execute(self, script: str) -> None:
        if self.fail_on and self.fail_on in script:
            raise RuntimeError("syntax error")
        self.scripts.append(script)

    async def close(self) -> None:
        self.closed = True


async def test_apply_schema_runs_each_file_once_on_one_connection() -> None:
    conn = FakeConn()
    dsns: list[str] = []

    async def connect(dsn: str) -> FakeConn:
        dsns.append(dsn)
        return conn

    out = io.StringIO()
    files = db_apply.schema_files()
    applied = await db_apply.apply_schema(
        "postgres://u:p@localhost:5434/db", files, out=out, connect=connect
    )

    assert applied == LEGACY_ORDER
    assert dsns == ["postgresql://u:p@localhost:5434/db"]
    assert conn.scripts == [path.read_text(encoding="utf-8") for path in files]
    assert out.getvalue().splitlines() == [f"  적용 {name}" for name in LEGACY_ORDER]
    assert conn.closed


async def test_apply_schema_closes_the_connection_on_failure() -> None:
    conn = FakeConn(fail_on="create or replace view runs_blind")

    async def connect(_dsn: str) -> FakeConn:
        return conn

    with pytest.raises(RuntimeError):
        await db_apply.apply_schema(
            "postgres://h/db", db_apply.schema_files(), out=io.StringIO(), connect=connect
        )
    assert conn.closed and len(conn.scripts) == LEGACY_ORDER.index("runs-blind.view.sql")


def test_db_apply_without_database_url_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings())
    assert cli.main(["db-apply"]) == 1
    assert capsys.readouterr().err.strip() == "DATABASE_URL이 없습니다."


# ── seed-voices ───────────────────────────────────────────────────────────────


def no_settings() -> Settings:
    raise AssertionError("dry-run must not need settings")


def test_seed_dry_run_validates_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", no_settings)
    assert cli.main(["seed-voices", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "검증 완료 (dry-run — 아무것도 쓰지 않는다)" in out
    assert "61a12029-bc92-4753-97b5-1eb3c71b962c" in out
    assert "8c714355-5555-471e-a565-b09c7c2edb50" in out
    assert "합계 Voice 24 · 감정 49" in out
    assert "  Voice 1-ai → 61a12029-bc92-4753-97b5-1eb3c71b962c (1ai.json)" in out


def test_seed_files_option_selects_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", no_settings)
    assert cli.main(["seed-voices", "--dry-run", "--files=1ai.json"]) == 0
    assert "합계 Voice 1 · 감정 6" in capsys.readouterr().out


@pytest.mark.parametrize("files", ["../1ai.json", "1ai.txt", "a b.json"])
def test_seed_files_option_rejects_paths(files: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["seed-voices", "--dry-run", f"--files={files}"]) == 1
    assert capsys.readouterr().err.strip() == seed_voices.BAD_FILES_ARG


def test_seed_without_database_url_exits_1_after_the_plan(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings())
    assert cli.main(["seed-voices"]) == 1
    captured = capsys.readouterr()
    assert "적재 시작" in captured.out
    assert captured.err.strip() == seed_voices.MISSING_DATABASE_URL


def test_seed_conflict_exits_1_with_the_conflict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cli, "get_settings", lambda: Settings(database_url="postgres://u:p@localhost:5434/db")
    )

    async def conflicting(_url: str, _bundles: Any) -> Any:
        raise VoiceSeedConflict('1ai.json:voice.name: DB="x", seed="1-ai"')

    monkeypatch.setattr(seed_voices, "load_seed", conflicting)
    assert cli.main(["seed-voices"]) == 1
    assert capsys.readouterr().err.startswith("voice seed conflict: 1ai.json:voice.name")


def test_seed_success_prints_results(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cli, "get_settings", lambda: Settings(database_url="postgres://u:p@localhost:5434/db")
    )

    async def loaded(url: str, bundles: Any) -> Any:
        assert url == "postgres://u:p@localhost:5434/db"
        return [
            {
                "id": b.config["voice_id"],
                "name": b.config["name"],
                "version": 1,
                "emotions": 6,
                "created": i == 0,
            }
            for i, b in enumerate(bundles)
        ]

    monkeypatch.setattr(seed_voices, "load_seed", loaded)
    assert cli.main(["seed-voices"]) == 0
    out = capsys.readouterr().out
    assert "  생성 1-ai → 61a12029-bc92-4753-97b5-1eb3c71b962c (published v1, 감정 6)" in out
    assert "  검증 3-ai → 8c714355-5555-471e-a565-b09c7c2edb50 (published v1, 감정 6)" in out
    assert "완료. 원장 확인: GET /api/v1/voices" in out


def test_duplicate_uuid_across_seed_files_is_refused(tmp_path: Path) -> None:
    text = (VOICE_SEED_DIR / "1ai.json").read_text(encoding="utf-8")
    (tmp_path / "a.json").write_text(text, encoding="utf-8")
    (tmp_path / "b.json").write_text(text, encoding="utf-8")
    files = seed_voices.select_seed_files(tmp_path, None)
    with pytest.raises(seed_voices.SeedCommandError) as raised:
        seed_voices.load_bundles(tmp_path, files)
    assert str(raised.value) == (
        "Seed UUID가 중복됩니다: 61a12029-bc92-4753-97b5-1eb3c71b962c (a.json:voice, b.json:voice)"
    )


# ── migrate-storage ───────────────────────────────────────────────────────────


def test_migration_defaults_to_dry_run_and_needs_explicit_writes() -> None:
    assert migration_mode([]) == "dry-run"
    assert migration_mode(["--execute"]) == "execute"
    assert migration_mode(["--verify-only"]) == "verify"
    with pytest.raises(MigrationError, match="함께 사용할 수 없습니다"):
        migration_mode(["--execute", "--verify-only"])


def test_object_manifest_dedupes_keys_and_refuses_size_conflicts() -> None:
    assert merge_object_rows(
        [
            {"object_key": "runs/b.mp3", "bytes": 2},
            {"object_key": "runs/a.mp3", "bytes": "1"},
            {"object_key": "runs/a.mp3", "bytes": 1},
            {"object_key": None, "bytes": 3},
            {"object_key": "runs/c.mp3", "bytes": None},
        ]
    ) == [
        {"key": "runs/a.mp3", "bytes": 1},
        {"key": "runs/b.mp3", "bytes": 2},
        {"key": "runs/c.mp3", "bytes": None},
    ]
    with pytest.raises(MigrationError, match="서로 다른 크기"):
        merge_object_rows(
            [{"object_key": "runs/a.mp3", "bytes": 1}, {"object_key": "runs/a.mp3", "bytes": 2}]
        )


def test_tables_include_the_job_mailbox_and_ledger_in_fk_order() -> None:
    assert "generation_jobs" in TABLES and "generation_runners" in TABLES
    ledger = [
        "voices",
        "voice_baselines",
        "voice_emotions",
        "voice_emotion_models",
        "voice_drafts",
        "voice_draft_emotions",
        "voice_publications",
    ]
    assert [table for table in TABLES if table in ledger] == ledger
    assert TABLES.index("runs") < TABLES.index("run_calls")
    assert GENERATION_JOB_PREFIX == "generation-jobs/"


def test_json_columns_are_sent_as_json_text() -> None:
    assert encode_column(["a", "b"], True) == '["a","b"]'
    assert encode_column({"resume": True}, True) == '{"resume":true}'
    assert encode_column('{"already":"text"}', True) == '{"already":"text"}'
    assert encode_column(None, True) is None
    assert encode_column(["a"], False) == ["a"]


def env(**overrides: str) -> dict[str, str]:
    values = {
        "SOURCE_DATABASE_URL": "postgres://src_user:fake-src-pass@localhost:5434/source",
        "TARGET_DATABASE_URL": "postgres://dst_user:fake-dst-pass@localhost:5434/target",
        "SOURCE_S3_BUCKET": "source-bucket",
        "TARGET_S3_BUCKET": "target-bucket",
    }
    values.update(overrides)
    return {key: value for key, value in values.items() if value}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"SOURCE_DATABASE_URL": ""}, "SOURCE_DATABASE_URL이 없습니다."),
        ({"TARGET_S3_BUCKET": ""}, "TARGET_S3_BUCKET이 없습니다."),
        (
            {"TARGET_DATABASE_URL": "postgres://src_user:fake-src-pass@localhost:5434/source"},
            "소스와 대상 DATABASE_URL이 같습니다.",
        ),
        ({"TARGET_S3_BUCKET": "source-bucket"}, "소스와 대상 S3 버킷이 같습니다."),
        ({"SOURCE_S3_ACCESS_KEY_ID": "fake-id"}, "SOURCE_S3_SECRET_ACCESS_KEY이 없습니다."),
    ],
)
def test_migration_safety_checks(overrides: dict[str, str], message: str) -> None:
    with pytest.raises(MigrationError) as raised:
        plan_migration(env(**overrides), [])
    assert str(raised.value) == message


def test_same_bucket_on_different_endpoints_is_allowed() -> None:
    plan = plan_migration(
        env(TARGET_S3_BUCKET="source-bucket", TARGET_S3_ENDPOINT="http://localhost:9010"),
        ["--verify-only"],
    )
    assert plan.mode == "verify" and plan.target.endpoint == "http://localhost:9010"
    assert "fake-src-pass" not in repr(plan)


def test_cli_prints_failures_as_json_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in env(
        TARGET_DATABASE_URL="postgres://src_user:fake-src-pass@localhost:5434/source"
    ).items():
        monkeypatch.setenv(key, value)
    assert cli.main(["migrate-storage"]) == 1
    captured = capsys.readouterr()
    failure = json.loads(captured.err)
    assert failure == {
        "name": "MigrationError",
        "message": "소스와 대상 DATABASE_URL이 같습니다.",
        "verification": None,
    }
    assert "fake-src-pass" not in captured.err + captured.out


class FakePg:
    def __init__(self, counts: dict[str, int], object_rows: list[dict[str, Any]]) -> None:
        self.counts = counts
        self.object_rows = object_rows
        self.closed = False

    async def fetchval(self, sql: str) -> int:
        table = sql.split('"')[1]
        return self.counts.get(table, 0)

    async def fetch(self, _sql: str) -> list[dict[str, Any]]:
        return self.object_rows

    async def close(self) -> None:
        self.closed = True


class FakeS3:
    def __init__(self, objects: dict[str, int]) -> None:
        self.objects = objects
        self.uploads: list[str] = []
        self.closed = False

    def list_objects_v2(self, **request: Any) -> dict[str, Any]:
        keys = sorted(key for key in self.objects if key.startswith(request["Prefix"]))
        start = int(request.get("ContinuationToken", 0))
        page = keys[start : start + 1]
        truncated = start + 1 < len(keys)
        return {
            "Contents": [{"Key": key, "Size": self.objects[key]} for key in page],
            "IsTruncated": truncated,
            "NextContinuationToken": str(start + 1) if truncated else None,
        }

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803 - boto3 names
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                "HeadObject",
            )
        return {"ContentLength": self.objects[Key], "ContentType": "audio/wav"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803 - boto3 names
        return {"Body": io.BytesIO(b"x" * self.objects[Key])}

    def upload_fileobj(self, body: Any, bucket: str, key: str, ExtraArgs: dict[str, str]) -> None:  # noqa: N803
        self.objects[key] = len(body.read())
        self.uploads.append(key)

    def close(self) -> None:
        self.closed = True


async def test_dry_run_counts_rows_and_objects_without_writing() -> None:
    source_pg = FakePg(
        {"runs": 2, "run_calls": 3}, [{"object_key": "runs/r/calls/1-A-0.mp3", "bytes": 5}]
    )
    target_pg = FakePg({}, [])
    connections = iter([source_pg, target_pg])
    source_s3 = FakeS3(
        {"generation-jobs/j/a.wav": 4, "generation-jobs/j/b.wav": 6, "runs/r/calls/1-A-0.mp3": 5}
    )
    target_s3 = FakeS3({})
    clients = iter([source_s3, target_s3])

    async def connect(_dsn: str) -> FakePg:
        return next(connections)

    report = await run_migration(
        env(), [], connect=connect, client_factory=lambda _config: next(clients)
    )

    assert report["mode"] == "dry-run" and report["writes"] is False
    assert report["objects"] == 3
    assert report["sourceCounts"]["runs"] == 2 and list(report["sourceCounts"]) == TABLES
    assert target_s3.uploads == []
    assert source_pg.closed and target_pg.closed and source_s3.closed and target_s3.closed


def test_copy_objects_skips_same_size_and_refuses_different_size() -> None:
    source = plan_migration(env(), []).source
    target = plan_migration(env(), []).target
    src = FakeS3({"runs/a.mp3": 3, "runs/b.mp3": 4})
    dst = FakeS3({"runs/a.mp3": 3})
    result = migrate_storage.copy_objects(
        src,
        dst,
        source,
        target,
        [{"key": "runs/a.mp3", "bytes": 3}, {"key": "runs/b.mp3", "bytes": 4}],
    )
    assert result == {"copied": 1, "skipped": 1} and dst.uploads == ["runs/b.mp3"]

    with pytest.raises(MigrationError, match="대상 객체의 크기가 다릅니다"):
        migrate_storage.copy_objects(
            src, FakeS3({"runs/a.mp3": 9}), source, target, [{"key": "runs/a.mp3", "bytes": 3}]
        )
    with pytest.raises(MigrationError, match="DB와 S3의 객체 크기가 다릅니다"):
        migrate_storage.copy_objects(src, dst, source, target, [{"key": "runs/a.mp3", "bytes": 7}])
    with pytest.raises(MigrationError, match="소스 객체가 없습니다"):
        migrate_storage.copy_objects(
            src, dst, source, target, [{"key": "runs/zzz.mp3", "bytes": None}]
        )

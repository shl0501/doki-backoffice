"""Storage assembly: the startup configuration check plus the pool, S3 client and repositories.

Port of ``backoffice/backend/store/catalog.mjs``. Without ``DATABASE_URL`` or ``S3_BUCKET`` the
service refuses to start instead of serving an empty catalog.
"""

from dataclasses import dataclass

from app.config import Settings
from app.db.emotion_scripts_repository import EmotionScriptsRepository
from app.db.generation_jobs_repository import GenerationJobsRepository
from app.db.runs_repository import RunsRepository
from app.db.session import Database
from app.db.voice_designs_repository import VoiceDesignsRepository
from app.db.voice_ledger_repository import VoiceLedgerRepository
from app.storage.object_store import ObjectStore, s3_config_from_settings

STORAGE_ENGINE = "pg"


class StorageConfigError(RuntimeError):
    """Required storage settings are missing."""


def missing_storage_settings(settings: Settings) -> list[str]:
    missing = []
    if not settings.has_database_config:
        missing.append("DATABASE_URL")
    if not settings.has_object_store_config:
        missing.append("S3_BUCKET")
    return missing


def assert_storage_config(settings: Settings) -> None:
    """Raise when DATABASE_URL or S3_BUCKET is missing, naming every missing setting."""

    missing = missing_storage_settings(settings)
    if missing:
        raise StorageConfigError(
            f"저장 설정이 없습니다: {', '.join(missing)}. "
            "로컬은 `docker compose up -d`로 Postgres·MinIO를 띄우고 APP_ENV=local로 실행합니다."
        )


@dataclass(frozen=True)
class Storage:
    database: Database
    objects: ObjectStore
    runs: RunsRepository
    generation_jobs: GenerationJobsRepository
    voice_ledger: VoiceLedgerRepository
    voice_designs: VoiceDesignsRepository
    emotion_scripts: EmotionScriptsRepository
    # Reported by GET /health as `storage`.
    engine: str = STORAGE_ENGINE

    async def close(self) -> None:
        self.objects.close()
        await self.database.dispose()


def create_database(settings: Settings) -> Database:
    url = settings.database_url_value
    if url is None:
        raise StorageConfigError("DATABASE_URL이 없습니다.")
    return Database.from_url(url, pool_size=settings.database_pool_size)


def build_storage(settings: Settings) -> Storage:
    """Check the configuration, then assemble. Connections open lazily on first use."""

    assert_storage_config(settings)
    database = create_database(settings)
    objects = ObjectStore.from_config(s3_config_from_settings(settings))
    return Storage(
        database=database,
        objects=objects,
        runs=RunsRepository(database, objects),
        generation_jobs=GenerationJobsRepository(database, objects),
        voice_ledger=VoiceLedgerRepository(database, database),
        voice_designs=VoiceDesignsRepository(database),
        emotion_scripts=EmotionScriptsRepository(database),
    )

"""Assembly for the evaluation and operational commands: settings in, wired deps out.

Same split as :mod:`app.storage.components` (storage refuses to start unconfigured) and
:mod:`app.clients.components` (a missing client disables one path). Everything here is opened
inside an ``async with`` so a command cannot leak a pool, an S3 client or an httpx session.
"""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from app.clients.components import build_openai_client, voice_svc_base, voice_svc_token
from app.clients.voice_svc import VoiceSvcClient
from app.config import Settings
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.languages import LANGUAGE_TAG
from app.evaluation.ab_batch import AbBatchDeps
from app.evaluation.scoring import ScoringDeps
from app.generation.registry_store import LedgerRegistryStore, MissingRegistry, MissingScripts
from app.generation.run_state import WorkRoot
from app.media.ffmpeg import build_ffmpeg_client
from app.storage.components import Storage, build_storage


@dataclass
class EvaluationResources:
    """Storage, the product API client, the encoder and the work root, all live."""

    settings: Settings
    storage: Storage
    voice_svc: Any
    media: Any
    work: WorkRoot
    registry: Any
    out: TextIO

    @property
    def work_root(self) -> Path:
        return self.work.root

    def ab_deps(self, *, openai: Any = None) -> AbBatchDeps:
        return AbBatchDeps(
            runs=self.storage.runs,
            ledger=self.storage.voice_ledger,
            voice_svc=self.voice_svc,
            media=self.media,
            openai=openai,
            fish_api_key=self.settings.fish_audio_api_key_value,
            work_root=self.work_root,
            secrets=self.settings.secret_values(),
            out=self.out,
        )

    def scoring_deps(self) -> ScoringDeps:
        from app.generation.ports import ProsodyGateway, SpeakerGateway  # noqa: PLC0415 - lazy ML

        return ScoringDeps(
            runs=self.storage.runs,
            objects=self.storage.objects,
            media=self.media,
            speaker=SpeakerGateway(cache_dir=self.settings.ml_cache_dir),
            prosody=ProsodyGateway(),
            voice_svc=self.voice_svc,
            work_root=self.work_root,
            out=self.out,
        )


@asynccontextmanager
async def evaluation_resources(
    settings: Settings,
    *,
    voice_id: Any = None,
    base: Any = None,
    out: TextIO | None = None,
) -> AsyncIterator[EvaluationResources]:
    """Open storage + the product client for one command, and close both on the way out.

    ``base`` is the command's ``--server`` flag; without it the settings decide
    (``VOICE_SVC_BASE`` / ``EMOTION_VOICE_SERVER``).
    """

    storage = build_storage(settings)
    voice_svc = VoiceSvcClient(
        str(base) if base else voice_svc_base(settings), voice_svc_token(settings)
    )
    registry: Any = LedgerRegistryStore(storage.voice_ledger, voice_id=voice_id)
    try:
        yield EvaluationResources(
            settings=settings,
            storage=storage,
            voice_svc=voice_svc,
            media=build_ffmpeg_client(settings),
            work=WorkRoot(settings.work_root),
            registry=registry,
            out=out if out is not None else sys.stdout,
        )
    finally:
        await voice_svc.aclose()
        await storage.close()


def openai_client(settings: Settings) -> Any:
    """``None`` when ``OPENAI_API_KEY`` is unset; ``--generate-script`` then refuses."""

    return build_openai_client(settings)


def registry_for(storage: Storage | None, voice_id: Any) -> Any:
    return (
        MissingRegistry()
        if storage is None
        else LedgerRegistryStore(storage.voice_ledger, voice_id=voice_id)
    )


@asynccontextmanager
async def ledger_resources(
    settings: Settings, *, voice_id: Any = None
) -> AsyncIterator[tuple[Any, Any]]:
    """Just the ledger and its registry view — ``prune-registry`` needs no bucket."""

    from app.db.voice_ledger_repository import VoiceLedgerRepository  # noqa: PLC0415
    from app.storage.components import create_database  # noqa: PLC0415

    database = create_database(settings)
    try:
        ledger = VoiceLedgerRepository(database, database)
        yield ledger, LedgerRegistryStore(ledger, voice_id=voice_id)
    finally:
        await database.dispose()


@asynccontextmanager
async def evidence_resources(
    settings: Settings,
    *,
    config: Any,
    voice_id: Any = None,
    out: TextIO | None = None,
) -> AsyncIterator[Any]:
    """``accept-model``/``stress-test``: the ledger registry plus the pipeline ports (no S3)."""

    import httpx  # noqa: PLC0415 - only the real run needs a session

    from app.evaluation.acceptance import EvidenceDeps  # noqa: PLC0415 - avoid an import cycle
    from app.generation.ports import (  # noqa: PLC0415
        FishGateway,
        PipelineDeps,
        ProsodyGateway,
        SpeakerGateway,
    )

    async with ledger_resources(settings, voice_id=voice_id) as (ledger, registry):
        voice = await registry.voice_for(config)
        language = voice.get("language")
        if not isinstance(language, str) or LANGUAGE_TAG.fullmatch(language) is None:
            raise VoiceDomainError("원장 Voice의 language(언어)가 없거나 잘못되었습니다.")
        async with httpx.AsyncClient() as client:
            pipeline = PipelineDeps(
                fish=FishGateway(api_key=settings.fish_audio_api_key_value, client=client),
                ffmpeg=build_ffmpeg_client(settings),
                speaker=SpeakerGateway(cache_dir=settings.ml_cache_dir),
                prosody=ProsodyGateway(),
                registry=registry,
                scripts=MissingScripts(),
            )
            yield EvidenceDeps(
                config=config,
                pipeline=pipeline,
                registry=registry,
                ledger=ledger,
                work=WorkRoot(settings.work_root),
                out=out if out is not None else sys.stdout,
                language=language,
            )

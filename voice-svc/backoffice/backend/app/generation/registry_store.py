"""The emotion-model registry, read and written through the voice ledger in this process.

Source: the store half of voice-lab/lib/registry.mjs, which spoke HTTP to the backoffice API
(``createRunCatalogRegistryStore``). The pipeline now owns the repository directly, so the
twelve runner-only HTTP routes are gone; the document shape, the diff rule and the pruning
protection are unchanged.

Write rule (unchanged): only models that already have a ledger id get a PATCH, and only their
``active``/``notes``/``gate``/``stress``/``battery``/``acceptance``. New rows are created solely
by the worker's bulk candidate registration.
"""

import copy
import re
from collections.abc import Mapping
from typing import Any

from app.domain.voice.registry import registry_patches, voice_actor_name_for
from app.domain.voice.voice_models import to_registry_doc

UUID_TEXT = re.compile(r"[0-9a-fA-F-]{36}")


class RegistryUnavailable(RuntimeError):
    """The pipeline needs the ledger for versioning and pruning but has none."""


class LedgerRegistryStore:
    """``load``/``save`` against :class:`~app.db.voice_ledger_repository.VoiceLedgerRepository`.

    The key is the Voice UUID when ``--voice-id`` was given (the worker always passes it) and
    ``config.voice_actor_name`` otherwise, exactly like the JS ``VOICE_ID || voiceActorNameFor``.
    """

    def __init__(self, ledger: Any, *, voice_id: Any = None) -> None:
        self._ledger = ledger
        self._voice_id = voice_id
        self._cache: dict[str, dict[str, Any]] = {}
        self._snapshots: dict[str, Any] = {}
        self._voices: dict[str, dict[str, Any]] = {}

    def key_for(self, config: Mapping[str, Any]) -> str:
        return str(self._voice_id) if self._voice_id else voice_actor_name_for(config)

    async def _voice_for(self, key: str) -> dict[str, Any]:
        if UUID_TEXT.fullmatch(key):
            voice = await self._ledger.get_voice(key)
        else:
            listed = await self._ledger.list_voices()
            found = next((row for row in listed if row["name"] == key), None)
            if found is None:
                raise RegistryUnavailable(f"원장에 없는 Voice입니다: {key}")
            voice = await self._ledger.get_voice(found["id"])
        if voice is None:
            raise RegistryUnavailable(f"원장에 없는 Voice입니다: {key}")
        return voice

    async def load(self, config: Mapping[str, Any]) -> dict[str, Any]:
        key = self.key_for(config)
        if key in self._cache:
            return self._cache[key]
        voice = await self.voice_for(config)
        rows = [
            {**model, "reference_id": model.get("provider_reference_id")}
            for model in (voice.get("emotion_models") or [])
        ]
        registry = to_registry_doc(rows)
        self._cache[key] = registry
        self._snapshots[key] = copy.deepcopy(registry)
        return registry

    async def voice_for(self, config: Mapping[str, Any]) -> dict[str, Any]:
        """같은 원장 snapshot에서 모델과 standalone evidence의 언어를 읽는다."""

        key = self.key_for(config)
        if key not in self._voices:
            self._voices[key] = await self._voice_for(key)
        return self._voices[key]

    async def save(self, registry: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
        key = self.key_for(config)
        patched = []
        for model_id, patch in registry_patches(self._snapshots.get(key), registry):
            await self._ledger.update_model(model_id, patch)
            patched.append(model_id)
        self._cache[key] = registry  # type: ignore[assignment]
        self._snapshots[key] = copy.deepcopy(registry)
        return {"registry": registry, "patched": patched}

    async def protected_reference_ids(self) -> set[Any]:
        """Reference ids of models a published Voice is serving right now — never pruned."""

        ids: set[Any] = set()
        for listed in await self._ledger.list_voices():
            if not listed.get("published_version"):
                continue
            voice = await self._ledger.get_voice(listed["id"])
            published = (voice or {}).get("published") or {}
            for entry in published.get("emotions") or []:
                if entry.get("provider_reference_id"):
                    ids.add(entry["provider_reference_id"])
        return ids


class MissingRegistry:
    """Stand-in when no ledger is configured: every call says so, loudly."""

    _MESSAGE = (
        "감정 모델 레지스트리를 읽을 수 없습니다 — DATABASE_URL 을 설정하고 원장을 붙이세요 "
        "(클론 버전 채번·프루닝·인수 증거 기록이 원장을 씁니다)."
    )

    async def load(self, config: Mapping[str, Any]) -> dict[str, Any]:
        raise RegistryUnavailable(self._MESSAGE)

    async def save(self, registry: Mapping[str, Any], config: Mapping[str, Any]) -> Any:
        raise RegistryUnavailable(self._MESSAGE)

    async def protected_reference_ids(self) -> set[Any]:
        raise RegistryUnavailable(self._MESSAGE)


class ScriptsUnavailable(RuntimeError):
    """Stage 3 needs the emotion script pools and this process has no database."""


class DbScriptSource:
    """:class:`~app.generation.ports.ScriptPort` over ``EmotionScriptsRepository``."""

    def __init__(self, repo: Any) -> None:
        self._repo = repo

    async def pools(self, language: str) -> dict[str, Any]:
        return await self._repo.pools(language)


class MissingScripts:
    """Stand-in when no database is configured."""

    _MESSAGE = (
        "감정 대본을 읽을 수 없습니다 — DATABASE_URL 을 설정하세요 "
        "(대본은 파일이 아니라 emotion_script_lines 표에 있다)."
    )

    async def pools(self, language: str) -> dict[str, Any]:
        raise ScriptsUnavailable(self._MESSAGE)

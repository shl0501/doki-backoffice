"""The outside world as the stages see it: Fish, ffmpeg, the speaker model and prosody.

Every stage takes these through :class:`~app.generation.context.RunContext`, so a test can drive
the whole pipeline with fakes and no network, no encoder and no torch. The real implementations
are thin wrappers over :mod:`app.clients.fish`, :mod:`app.media.ffmpeg` and :mod:`app.ml`.

Intentional change: the pipeline's TTS calls do not ask for the ffprobe measurement the JS
``requestAudio`` always took. The pipeline discarded that record, and it cost three ffmpeg
processes per synthesized line; the measured path (A/B evaluation, Task 6) keeps it.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.clients import fish as fish_api


class FishPort(Protocol):
    """The Fish Audio calls the generation stages make."""

    async def search_trained_voices(
        self, *, language: Any, sort_by: Any, limit: int
    ) -> list[dict[str, Any]]: ...

    async def request_audio(
        self, *, endpoint: Any, model: Any, request: Mapping[str, Any], output_path: str
    ) -> Mapping[str, Any]: ...

    async def request_voice_design(
        self,
        *,
        endpoint: Any,
        instruction: Any,
        reference_text: Any,
        language: Any,
        n: Any,
        seed: Any,
    ) -> list[Any]: ...

    async def create_clone_model(
        self,
        *,
        title: Any,
        clips: Sequence[Mapping[str, Any]],
        visibility: str = "private",
        cover_image_path: Any = None,
    ) -> Mapping[str, Any]: ...

    async def delete_voice_model(self, *, reference_id: Any) -> None: ...

    async def tts_inline_reference(
        self,
        *,
        endpoint: Any,
        model: Any,
        request: Mapping[str, Any],
        reference_path: str,
        reference_text: Any,
        output_path: str,
    ) -> Mapping[str, Any]: ...


# A synthesis call is safe to repeat (it only writes its own output file), and a run makes
# several hundred of them: one dropped connection or one 502 used to end the whole job. The
# waits are between attempts, so a call is tried ``len(TRANSIENT_WAITS) + 1`` times.
# Clone creation and voice design are not retried — a repeat could leave a second model behind.
TRANSIENT_WAITS = (2.0, 10.0)


def is_transient(error: BaseException) -> bool:
    """A dropped or timed-out connection, or Fish answering 429 / 5xx."""

    if isinstance(error, httpx.TransportError):
        return True
    status = getattr(error, "status", None)
    return (
        isinstance(error, fish_api.FishError) and bool(status) and (status == 429 or status >= 500)
    )


@dataclass
class FishGateway:
    """:class:`FishPort` over one shared ``httpx.AsyncClient`` and one API key."""

    api_key: Any
    client: httpx.AsyncClient | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    async def _synthesize(self, call: Callable[[], Awaitable[Mapping[str, Any]]]) -> Any:
        for wait in TRANSIENT_WAITS:
            try:
                return await call()
            except Exception as error:
                if not is_transient(error):
                    raise
                await self.sleep(wait)
        return await call()

    async def search_trained_voices(
        self, *, language: Any, sort_by: Any, limit: int
    ) -> list[dict[str, Any]]:
        return await fish_api.search_trained_voices(
            api_key=self.api_key,
            language=language,
            sort_by=sort_by,
            limit=limit,
            client=self.client,
        )

    async def request_audio(
        self, *, endpoint: Any, model: Any, request: Mapping[str, Any], output_path: str
    ) -> Mapping[str, Any]:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        return await self._synthesize(
            lambda: fish_api.request_audio(
                endpoint=endpoint,
                api_key=self.api_key,
                model=model,
                request=request,
                output_path=output_path,
                client=self.client,
            )
        )

    async def request_voice_design(
        self,
        *,
        endpoint: Any,
        instruction: Any,
        reference_text: Any,
        language: Any,
        n: Any,
        seed: Any,
    ) -> list[Any]:
        return await fish_api.request_voice_design(
            endpoint=endpoint,
            api_key=self.api_key,
            instruction=instruction,
            reference_text=reference_text,
            language=language,
            n=n,
            seed=seed,
            client=self.client,
        )

    async def create_clone_model(
        self,
        *,
        title: Any,
        clips: Sequence[Mapping[str, Any]],
        visibility: str = "private",
        cover_image_path: Any = None,
    ) -> Mapping[str, Any]:
        return await fish_api.create_clone_model(
            api_key=self.api_key,
            title=title,
            clips=clips,
            visibility=visibility,
            cover_image_path=cover_image_path,
            client=self.client,
        )

    async def delete_voice_model(self, *, reference_id: Any) -> None:
        await fish_api.delete_voice_model(
            api_key=self.api_key, reference_id=reference_id, client=self.client
        )

    async def tts_inline_reference(
        self,
        *,
        endpoint: Any,
        model: Any,
        request: Mapping[str, Any],
        reference_path: str,
        reference_text: Any,
        output_path: str,
    ) -> Mapping[str, Any]:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        return await self._synthesize(
            lambda: fish_api.tts_inline_reference(
                api_key=self.api_key,
                model=model,
                request=request,
                reference_path=reference_path,
                reference_text=reference_text,
                output_path=output_path,
                endpoint=endpoint,
                client=self.client,
            )
        )


class SpeakerPort(Protocol):
    """Speaker embeddings and the numbers derived from them."""

    async def embed(self, clips: Iterable[Mapping[str, Any]]) -> dict[Any, list[float]]: ...

    def build_centroid(self, embeddings: Mapping[Any, Sequence[float]]) -> dict[str, Any]: ...

    def score_against_profile(
        self, embeddings: Mapping[Any, Sequence[float]], profile: Mapping[str, Any]
    ) -> dict[str, Any]: ...

    def calibrate_threshold(
        self, embeddings: Mapping[Any, Sequence[float]], pairs: Iterable[Mapping[str, Any]]
    ) -> dict[str, Any]: ...


@dataclass
class SpeakerGateway:
    """:class:`SpeakerPort` over :mod:`app.ml.speaker_embed` (torch is imported lazily)."""

    cache_dir: Path
    model: Any = None

    async def embed(self, clips: Iterable[Mapping[str, Any]]) -> dict[Any, list[float]]:
        from app.ml import speaker_embed  # noqa: PLC0415 - optional extra `ml`

        rows = await speaker_embed.embed_clips_async(
            clips, cache_dir=self.cache_dir, model=self.model
        )
        return speaker_embed.embeddings_from_rows(rows)

    def build_centroid(self, embeddings: Mapping[Any, Sequence[float]]) -> dict[str, Any]:
        from app.ml import speaker_embed  # noqa: PLC0415

        return speaker_embed.build_centroid(embeddings)

    def score_against_profile(
        self, embeddings: Mapping[Any, Sequence[float]], profile: Mapping[str, Any]
    ) -> dict[str, Any]:
        from app.ml import speaker_embed  # noqa: PLC0415

        return speaker_embed.score_against_profile(embeddings, profile)

    def calibrate_threshold(
        self, embeddings: Mapping[Any, Sequence[float]], pairs: Iterable[Mapping[str, Any]]
    ) -> dict[str, Any]:
        from app.ml import speaker_embed  # noqa: PLC0415

        return speaker_embed.calibrate_threshold(embeddings, pairs)


class ProsodyPort(Protocol):
    async def measure_contours(
        self, clips: Iterable[Mapping[str, Any]]
    ) -> dict[Any, dict[str, Any]]: ...

    async def prosody_gate(self, clip: Mapping[str, Any]) -> dict[str, Any]: ...


@dataclass
class ProsodyGateway:
    """:class:`ProsodyPort` over :mod:`app.ml.prosody` (parselmouth is imported lazily)."""

    async def measure_contours(
        self, clips: Iterable[Mapping[str, Any]]
    ) -> dict[Any, dict[str, Any]]:
        from app.ml import prosody  # noqa: PLC0415

        return await prosody.measure_contours_async(clips)

    async def prosody_gate(self, clip: Mapping[str, Any]) -> dict[str, Any]:
        from app.ml import prosody  # noqa: PLC0415

        return await prosody.prosody_gate_async(clip)


EMOTION_FEATURE_EXTRACTORS = ("praat", "opensmile")


class EmotionFeaturePort(Protocol):
    """The six literature-gate features of each clip, by the named extractor."""

    async def measure(
        self, clips: Iterable[Mapping[str, Any]], *, extractor: str
    ) -> dict[Any, dict[str, float] | None]: ...


@dataclass
class EmotionFeatureGateway:
    """:class:`EmotionFeaturePort` over :mod:`app.ml.emotion_features` / :mod:`app.ml.egemaps`."""

    async def measure(
        self, clips: Iterable[Mapping[str, Any]], *, extractor: str
    ) -> dict[Any, dict[str, float] | None]:
        if extractor == "opensmile":
            from app.ml import egemaps  # noqa: PLC0415 - needs opensmile, installed by hand

            return await egemaps.measure_async(clips)
        from app.ml import emotion_features  # noqa: PLC0415 - optional extra `ml`

        return await emotion_features.measure_async(clips)


class QualityPort(Protocol):
    """Transcripts and predicted naturalness for the content / MOS gates.

    Clips are ``{id, wav, text}``; ``text`` is the script, which the models never read (it is
    there for the record and for test doubles).
    """

    async def transcribe(
        self, clips: Iterable[Mapping[str, Any]], *, language: str
    ) -> dict[Any, str | None]: ...

    async def mos(self, clips: Iterable[Mapping[str, Any]]) -> dict[Any, float | None]: ...


@dataclass
class QualityGateway:
    """:class:`QualityPort` over :mod:`app.ml.asr` / :mod:`app.ml.mos` (models load lazily)."""

    cache_dir: Path

    async def transcribe(
        self, clips: Iterable[Mapping[str, Any]], *, language: str
    ) -> dict[Any, str | None]:
        from app.ml import asr  # noqa: PLC0415 - optional extra `ml`

        return await asr.transcribe_async(clips, language=language, cache_dir=self.cache_dir)

    async def mos(self, clips: Iterable[Mapping[str, Any]]) -> dict[Any, float | None]:
        from app.ml import mos  # noqa: PLC0415 - optional extra `ml`

        return await mos.score_async(clips, cache_dir=self.cache_dir)


class RegistryPort(Protocol):
    """The emotion-model registry document, backed by the voice ledger."""

    async def load(self, config: Mapping[str, Any]) -> dict[str, Any]: ...

    async def save(self, registry: Mapping[str, Any], config: Mapping[str, Any]) -> Any: ...

    async def protected_reference_ids(self) -> set[Any]: ...


class ScriptPort(Protocol):
    """The per-language emotion script pools Stage 3 snapshots (``emotion_script_lines``)."""

    async def pools(self, language: str) -> dict[str, Any]:
        """``{"emotions": {emotion: [text…]}, "validation": [text…]}`` — enabled lines in order."""
        ...


@dataclass
class PipelineDeps:
    """Everything a stage reaches outside its own process."""

    fish: FishPort
    ffmpeg: Any
    speaker: SpeakerPort
    prosody: ProsodyPort
    registry: RegistryPort
    scripts: ScriptPort
    emotion_features: EmotionFeaturePort | None = None
    quality: QualityPort | None = None
    extra: dict[str, Any] = field(default_factory=dict)

"""Fish Audio over httpx REST. The ``fish-audio`` SDK is not a dependency of this backend.

Merges the three legacy JS call sites:

- ``voice-lab/generation/fish-api.mjs`` — trained-voice search, voice design, clone model create
  and delete, and the msgpack inline-reference TTS.
- ``voice-lab/lib/internal/fish-tts-lib.mjs`` ``requestAudio`` — the measured TTS that writes a
  file and probes it (used by the generation pipeline and A/B evaluation).
- ``backoffice/backend/adapters/fish-tts.mjs`` ``requestSpeech`` — the streaming TTS for candidate
  audition (the API image has no ffmpeg, so it never touches the bytes).
- ``voice-lab/evaluation/ab/tts.mjs`` ``createTtsCaller.send`` — ``requestAudio`` with one retry.

**SDK call → REST endpoint.** The JS used the SDK for three calls only; the package is not
installed in this repository, so the mapping is stated here rather than inferred from its source:

===================================== ==========================================================
``client.voices.search(...)``         ``GET https://api.fish.audio/model`` (page_size, page_number,
                                      sort_by, language)
``client.voices.delete(reference_id)````DELETE https://api.fish.audio/model/{reference_id}``
``client.textToSpeech.convert(...)``  ``POST <tts endpoint>``; msgpack when a reference carries
                                      inline audio bytes, JSON otherwise
REST ``POST /model``                  ``POST https://api.fish.audio/model`` (multipart clone create)
===================================== ==========================================================

**Request bodies are never invented here.** Every TTS body comes from
:func:`app.domain.voice.recipe.merge_tts_request` (via ``build_audition_request`` or
``AbTtsPreparer.prepare``), whose source of truth is the product API's ``GET /tts/recipe``.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.clients.errors import ClientError
from app.domain.voice._js import coalesce, is_nullish, js_str, prop, truthy, u16_slice, utc_now_iso
from app.domain.voice.recipe import AbTtsPreparer, create_ab_tts_preparer
from app.domain.voice.runtime_utils import round_ms, sha256

FISH_API_BASE = "https://api.fish.audio"
MODEL_ENDPOINT = f"{FISH_API_BASE}/model"
DEFAULT_TTS_ENDPOINT = f"{FISH_API_BASE}/v1/tts"
# The pipeline configs carry the same URL (`fish.voice_design_endpoint`); the screen's design
# (app.services.voice_design) has no config set, so it uses this.
DEFAULT_VOICE_DESIGN_ENDPOINT = f"{FISH_API_BASE}/v1/voice-design"

DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_SEARCH_TIMEOUT_SECONDS = 60.0
DEFAULT_CLONE_TIMEOUT_SECONDS = 240.0
DEFAULT_VOICE_DESIGN_TIMEOUT_SECONDS = 300.0
# ab/tts.mjs withRetry: one retry, one second apart.
RETRY_WAIT_SECONDS = 1.0

MISSING_KEY_AUDITION = "FISH_AUDIO_API_KEY 가 없어 후보를 들을 수 없습니다."
MISSING_KEY_PURGE = "FISH_AUDIO_API_KEY 가 없어 Fish 모델을 지울 수 없습니다."
DEFAULT_AUDIO_CONTENT_TYPE = "audio/mpeg"
VOICE_DESIGN_MODEL_HEADER = "voice-design-1"
REFERENCE_TEXT_LIMIT = 150

# The ffmpeg adapter is injected (``app.clients.components`` wires ``FfmpegClient.probe_audio``).
# A caller that passes nothing gets this instead of a probe that never ran. A *missing* ffmpeg is
# a different record: the adapter reports the JS reason ("FFmpeg/FFprobe를 찾지 못했습니다.").
PROBE_NOT_WIRED = {
    "available": False,
    "reason": "오디오 probe 어댑터가 연결되지 않았습니다.",
}

_URI_COMPONENT_SAFE = "-_.!~*'()"

ProbeFn = Callable[[str], Awaitable[Mapping[str, Any]]]


class FishError(ClientError):
    """Fish Audio refused the call, answered nothing usable, or is not configured."""


def guess_mime(path: str) -> str:
    if path.endswith(".wav"):
        return "audio/wav"
    if path.endswith(".mp3"):
        return "audio/mpeg"
    return "application/octet-stream"


def _base_name(path: str) -> str:
    """``path.split(/[\\\\/]/).pop()`` — the JS basename, on either separator."""

    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _headers(api_key: Any, *, model: Any = None, content_type: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {js_str(api_key)}"}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if model is not None:
        headers["model"] = js_str(model)
    return headers


async def _read_text(response: httpx.Response) -> str:
    """``await response.text().catch(() => "")``."""

    try:
        return (await response.aread()).decode("utf-8", errors="replace")
    except (httpx.HTTPError, UnicodeDecodeError):
        return ""


def _status_line(response: httpx.Response) -> str:
    return f"{response.status_code} {response.reason_phrase}"


def _client_or_new(client: httpx.AsyncClient | None) -> tuple[httpx.AsyncClient, bool]:
    if client is not None:
        return client, False
    return httpx.AsyncClient(), True


async def _json_call(
    method: str,
    url: str,
    *,
    api_key: Any,
    client: httpx.AsyncClient | None,
    timeout: float,
    error_prefix: str,
    model: Any = None,
    body: Any = None,
    params: Mapping[str, Any] | None = None,
    files: Any = None,
    data: Any = None,
) -> Any:
    """One non-streaming Fish call. Non-2xx raises ``<prefix> (<status>)\\n<body>``."""

    http, owned = _client_or_new(client)
    try:
        content = None
        headers = _headers(
            api_key,
            model=model,
            content_type="application/json" if body is not None else None,
        )
        if body is not None:
            content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        response = await http.request(
            method,
            url,
            headers=headers,
            content=content,
            params=params,
            files=files,
            data=data,
            timeout=timeout,
        )
        if not response.is_success:
            text = await _read_text(response)
            raise FishError(
                f"{error_prefix} ({_status_line(response)})\n{text}",
                status=response.status_code,
                upstream_status=response.status_code,
                upstream_body=text,
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as cause:
            raise FishError(f"{error_prefix}: 응답이 JSON 이 아닙니다.") from cause
    finally:
        if owned:
            await http.aclose()


# ---------------------------------------------------------------------------------------------
# Candidate audition (backoffice/backend/adapters/fish-tts.mjs requestSpeech)
# ---------------------------------------------------------------------------------------------


@dataclass
class SpeechStream:
    """The streaming answer: ``content_type`` plus bytes the caller forwards untouched."""

    content_type: str
    response: httpx.Response
    _owned_client: httpx.AsyncClient | None = None

    async def aiter_bytes(self, chunk_size: int | None = None) -> AsyncIterator[bytes]:
        async for chunk in self.response.aiter_bytes(chunk_size):
            yield chunk

    async def aclose(self) -> None:
        await self.response.aclose()
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None


async def request_speech(
    *,
    api_key: Any,
    endpoint: Any,
    model: Any,
    request: Any,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> SpeechStream:
    """POST the audition body and hand back the undrained stream.

    Without a key this raises 503 **before** any call, exactly as the audition route promised.
    A non-2xx becomes 502 with ``upstream_status``, so the route reports "Fish refused" rather
    than pretending the backoffice failed.
    """

    if not truthy(api_key):
        raise FishError(MISSING_KEY_AUDITION, status=503)
    http, owned = _client_or_new(client)
    body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    outgoing = http.build_request(
        "POST",
        js_str(endpoint),
        headers=_headers(api_key, model=model, content_type="application/json"),
        content=body,
        timeout=timeout,
    )
    try:
        response = await http.send(outgoing, stream=True)
    except BaseException:
        if owned:
            await http.aclose()
        raise
    if not response.is_success:
        text = await _read_text(response)
        await response.aclose()
        if owned:
            await http.aclose()
        raise FishError(
            f"Fish Audio API 오류 ({_status_line(response)})\n{text}",
            status=502,
            upstream_status=response.status_code,
        )
    # `new Response(null)` had no body at all; on the wire that is a declared zero length.
    if response.headers.get("content-length") == "0":
        await response.aclose()
        if owned:
            await http.aclose()
        raise FishError("Fish Audio 응답 본문이 없습니다.", status=502)
    content_type = response.headers.get("content-type") or DEFAULT_AUDIO_CONTENT_TYPE
    return SpeechStream(content_type, response, http if owned else None)


# ---------------------------------------------------------------------------------------------
# Measured TTS (voice-lab/lib/internal/fish-tts-lib.mjs requestAudio)
# ---------------------------------------------------------------------------------------------


async def request_audio(
    *,
    endpoint: Any,
    api_key: Any,
    model: Any,
    request: Any,
    output_path: Any,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    probe: ProbeFn | None = None,
    clock: Callable[[], float] = time.perf_counter,
    now: Callable[[], str] = utc_now_iso,
) -> dict[str, Any]:
    """Synthesize one line to ``output_path`` and return the run record the goldens pin.

    Latency fields are milliseconds rounded like JS ``toFixed(2)``. ``probe`` is injected (the
    ffmpeg adapter is a later task); without one the record says the probe was not wired.
    """

    started_at = now()
    start = clock()
    http, owned = _client_or_new(client)
    try:
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        outgoing = http.build_request(
            "POST",
            js_str(endpoint),
            headers=_headers(api_key, model=model, content_type="application/json"),
            content=body,
            timeout=timeout,
        )
        response = await http.send(outgoing, stream=True)
        headers_ms = round_ms((clock() - start) * 1000)
        try:
            if not response.is_success:
                text = await _read_text(response)
                raise FishError(
                    f"Fish Audio API 오류 ({_status_line(response)})\n{text}",
                    status=response.status_code,
                    upstream_status=response.status_code,
                    upstream_body=text,
                )
            if response.headers.get("content-length") == "0":
                raise FishError("Fish Audio 응답 본문이 없습니다.")
            chunks: list[bytes] = []
            first_audio_ms: float | None = None
            async for chunk in response.aiter_bytes():
                if not chunk:
                    continue
                if first_audio_ms is None:
                    first_audio_ms = round_ms((clock() - start) * 1000)
                chunks.append(chunk)
            content_type = response.headers.get("content-type")
        finally:
            await response.aclose()
    finally:
        if owned:
            await http.aclose()

    audio = b"".join(chunks)
    if not audio:
        raise FishError("Fish Audio가 빈 오디오를 반환했습니다.")
    Path(output_path).write_bytes(audio)
    probed = dict(await probe(str(output_path))) if probe is not None else dict(PROBE_NOT_WIRED)
    return {
        "status": "passed",
        "started_at": started_at,
        "output": output_path,
        "request": request,
        "bytes": len(audio),
        "sha256": sha256(audio),
        "content_type": content_type,
        "headers_ms": headers_ms,
        "first_audio_ms": first_audio_ms,
        "total_ms": round_ms((clock() - start) * 1000),
        "chunk_count": len(chunks),
        "probe": probed,
    }


# ---------------------------------------------------------------------------------------------
# A/B evaluation caller (voice-lab/evaluation/ab/tts.mjs createTtsCaller)
# ---------------------------------------------------------------------------------------------


def is_retryable(error: BaseException) -> bool:
    """``!error?.status || 429 || >= 500`` — a falsy status (0, missing) retries too."""

    status = getattr(error, "status", None)
    if not status:
        return True
    return status == 429 or status >= 500


RequestAudioFn = Callable[..., Awaitable[Mapping[str, Any]]]


@dataclass
class AbTtsCaller:
    """``prepare()`` splits the wire payload from the recorded request; ``send()`` calls Fish.

    The split exists so a failed call still records the request that was meant to go out.
    """

    preparer: AbTtsPreparer
    api_key: Any
    endpoint: Any
    request_audio_impl: RequestAudioFn = request_audio
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    retry_wait_seconds: float = RETRY_WAIT_SECONDS
    # ffmpeg probe for the written file; ``None`` records PROBE_NOT_WIRED.
    probe: ProbeFn | None = None

    @property
    def recipe_version(self) -> Any:
        return self.preparer.recipe_version

    def prepare(self, **kwargs: Any) -> dict[str, dict[str, Any]]:
        return self.preparer.prepare(**kwargs)

    async def _with_retry(self, run: Callable[[], Awaitable[Any]]) -> Any:
        attempt = 1
        while True:
            try:
                return await run()
            except Exception as error:
                if not is_retryable(error) or attempt == 2:
                    raise
                attempt += 1
                await self.sleep(self.retry_wait_seconds)

    async def send(
        self, *, payload: Mapping[str, Any], record: Any = None, output_path: Any
    ) -> dict[str, Any]:
        outcome = await self._with_retry(
            lambda: self.request_audio_impl(
                endpoint=self.endpoint,
                api_key=self.api_key,
                model=self.preparer.effective_model,
                request=payload,
                output_path=output_path,
                probe=self.probe,
            )
        )
        # The backoffice API receives the audio, so audio_asset_id stays empty here.
        return {
            **outcome,
            "audio_asset_id": None,
            "request": payload if is_nullish(record) else record,
        }


def create_ab_tts_caller(
    *,
    recipe: Any = None,
    voice_set: Any = None,
    model: Any = None,
    api_key: Any = None,
    request_audio_impl: RequestAudioFn | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    probe: ProbeFn | None = None,
) -> AbTtsCaller:
    """Validate the recipe, voice set and key up front (domain rules), then wire the call."""

    preparer = create_ab_tts_preparer(
        recipe=recipe, voice_set=voice_set, model=model, api_key=api_key
    )
    return AbTtsCaller(
        preparer=preparer,
        api_key=api_key,
        endpoint=prop(recipe, "endpoint"),
        request_audio_impl=request_audio_impl or request_audio,
        sleep=sleep or asyncio.sleep,
        probe=probe,
    )


# ---------------------------------------------------------------------------------------------
# Model catalogue (voice-lab/generation/fish-api.mjs)
# ---------------------------------------------------------------------------------------------

SEARCH_PAGES = 5
SEARCH_PAGE_SIZE = 50


async def search_trained_voices(
    *,
    api_key: Any,
    language: Any,
    sort_by: str = "task_count",
    limit: int = 8,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_SEARCH_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Popular trained voices, one per author (up to 5 pages x 50)."""

    picked: list[dict[str, Any]] = []
    seen_authors: set[Any] = set()
    for page in range(1, SEARCH_PAGES + 1):
        if len(picked) >= limit:
            break
        payload = await _json_call(
            "GET",
            MODEL_ENDPOINT,
            api_key=api_key,
            client=client,
            timeout=timeout,
            error_prefix="Fish Audio 보이스 검색 오류",
            params={
                "language": language,
                "sort_by": sort_by,
                "page_size": SEARCH_PAGE_SIZE,
                "page_number": page,
            },
        )
        items = coalesce(prop(payload, "items"), [])
        for item in items:
            if prop(item, "state") != "trained":
                continue
            author_id = coalesce(prop(prop(item, "author"), "_id"), prop(item, "_id"))
            if author_id in seen_authors:
                continue
            seen_authors.add(author_id)
            picked.append(
                {
                    "reference_id": prop(item, "_id"),
                    "title": prop(item, "title"),
                    "languages": coalesce(prop(item, "languages"), []),
                    "task_count": prop(item, "task_count"),
                    "like_count": prop(item, "like_count"),
                    "author_id": author_id,
                }
            )
            if len(picked) >= limit:
                break
        if not items:
            break
    if len(picked) < limit:
        raise FishError(
            f"trained 보이스가 부족합니다 ({len(picked)}/{limit}, language={js_str(language)})."
        )
    return picked


async def request_voice_design(
    *,
    endpoint: Any,
    api_key: Any,
    instruction: Any,
    reference_text: Any = None,
    language: Any = None,
    n: Any = None,
    seed: Any = None,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_VOICE_DESIGN_TIMEOUT_SECONDS,
) -> list[Any]:
    """Voice Design JSON API. Returns the candidate list as the API gave it."""

    body: dict[str, Any] = {"instruction": instruction, "n": n}
    if truthy(reference_text):
        body["reference_text"] = u16_slice(js_str(reference_text), 0, REFERENCE_TEXT_LIMIT)
    if truthy(language):
        body["language"] = language
    if not is_nullish(seed):
        body["seed"] = seed
    payload = await _json_call(
        "POST",
        js_str(endpoint),
        api_key=api_key,
        client=client,
        timeout=timeout,
        error_prefix="voice-design 오류",
        model=VOICE_DESIGN_MODEL_HEADER,
        body=body,
    )
    candidates = prop(payload, "candidates")
    if is_nullish(candidates):
        candidates = payload
    if not isinstance(candidates, list) or not candidates:
        raise FishError("voice-design 응답에 candidates가 없습니다.")
    return candidates


async def create_clone_model(
    *,
    api_key: Any,
    title: Any,
    clips: Sequence[Mapping[str, Any]],
    visibility: str = "private",
    cover_image_path: Any = None,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_CLONE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Multipart clone-model create. ``voices`` and ``texts`` repeat at the same index.

    A clip is ``{"path"}`` (read from disk) or ``{"data", "filename"?, "content_type"?}`` (bytes in
    hand — the screen's voice design clones a candidate straight from the object store).
    """

    files: list[tuple[str, tuple[str, bytes, str]]] = []
    if truthy(cover_image_path):
        cover = Path(js_str(cover_image_path)).read_bytes()
        files.append(("cover_image", ("cover.png", cover, "image/png")))
    with_texts = all(truthy(prop(clip, "text")) for clip in clips)
    texts: list[str] = []
    for clip in clips:
        data_bytes = prop(clip, "data")
        if isinstance(data_bytes, bytes | bytearray):
            name = js_str(coalesce(prop(clip, "filename"), "clip.wav"))
            mime = js_str(coalesce(prop(clip, "content_type"), guess_mime(name)))
            files.append(("voices", (name, bytes(data_bytes), mime)))
        else:
            path = js_str(prop(clip, "path"))
            files.append(("voices", (_base_name(path), Path(path).read_bytes(), guess_mime(path))))
        if with_texts:
            texts.append(js_str(prop(clip, "text")))
    data: dict[str, Any] = {
        "type": "tts",
        "title": js_str(title),
        "train_mode": "fast",
        "visibility": visibility,
    }
    if texts:
        data["texts"] = texts
    model = await _json_call(
        "POST",
        MODEL_ENDPOINT,
        api_key=api_key,
        client=client,
        timeout=timeout,
        error_prefix="클론 모델 생성 오류",
        files=files,
        data=data,
    )
    if not truthy(prop(model, "_id")):
        raise FishError("클론 모델 응답에 _id가 없습니다.")
    return {
        "reference_id": model["_id"],
        "state": prop(model, "state"),
        "title": prop(model, "title"),
    }


async def get_voice_model(
    *,
    api_key: Any,
    reference_id: Any,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_SEARCH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """``GET /model/{reference_id}`` → ``{title, description}`` — the model's own name and
    description on Fish (a voice-design model's description is its design prompt). Another
    account's private model is a ``FishError`` (403)."""

    quoted = quote(js_str(reference_id), safe=_URI_COMPONENT_SAFE)
    model = await _json_call(
        "GET",
        f"{MODEL_ENDPOINT}/{quoted}",
        api_key=api_key,
        client=client,
        timeout=timeout,
        error_prefix="Fish Audio 모델 조회 오류",
    )
    return {"title": prop(model, "title"), "description": prop(model, "description")}


async def delete_voice_model(
    *,
    api_key: Any,
    reference_id: Any,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_SEARCH_TIMEOUT_SECONDS,
) -> None:
    """``client.voices.delete(referenceId)`` — ``DELETE /model/{reference_id}``."""

    quoted = quote(js_str(reference_id), safe=_URI_COMPONENT_SAFE)
    await _json_call(
        "DELETE",
        f"{MODEL_ENDPOINT}/{quoted}",
        api_key=api_key,
        client=client,
        timeout=timeout,
        error_prefix="Fish Audio 보이스 삭제 오류",
    )


@dataclass
class _MsgpackEncoder:
    """Lazily imported msgpack encoder; inline reference audio cannot be sent as JSON."""

    packer: Any = field(default=None)

    def __call__(self, payload: Mapping[str, Any]) -> bytes:
        if self.packer is None:
            try:
                import msgpack  # noqa: PLC0415 - optional, only the inline-reference path needs it
            except ImportError as cause:
                raise FishError(
                    "인라인 reference TTS 에는 msgpack 인코더가 필요합니다 "
                    "(encode 를 주입하거나 msgpack 패키지를 설치하세요)."
                ) from cause
            self.packer = msgpack.packb
        return self.packer(payload, use_bin_type=True)


async def tts_inline_reference(
    *,
    api_key: Any,
    model: Any,
    request: Mapping[str, Any],
    reference_path: Any,
    reference_text: Any,
    output_path: Any,
    endpoint: Any = DEFAULT_TTS_ENDPOINT,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    encode: Callable[[Mapping[str, Any]], bytes] | None = None,
) -> dict[str, Any]:
    """TTS with inline reference audio (the SDK's msgpack path), written to ``output_path``."""

    path = js_str(reference_path)
    payload = {
        **request,
        "references": [
            {
                "audio": Path(path).read_bytes(),
                "text": reference_text,
                "filename": _base_name(path),
                "content_type": guess_mime(path),
            }
        ],
    }
    body = (encode or _MsgpackEncoder())(payload)
    http, owned = _client_or_new(client)
    try:
        response = await http.request(
            "POST",
            js_str(endpoint),
            headers=_headers(api_key, model=model, content_type="application/msgpack"),
            content=body,
            timeout=timeout,
        )
        if not response.is_success:
            text = await _read_text(response)
            raise FishError(
                f"Fish Audio API 오류 ({_status_line(response)})\n{text}",
                status=response.status_code,
                upstream_status=response.status_code,
                upstream_body=text,
            )
        audio = response.content
    finally:
        if owned:
            await http.aclose()
    if not audio:
        raise FishError("인라인 reference TTS가 빈 오디오를 반환했습니다.")
    target = Path(js_str(output_path))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(audio)
    return {"output": output_path, "bytes": len(audio)}

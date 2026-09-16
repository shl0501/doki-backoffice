"""ffmpeg/ffprobe adapter: convert, probe, concat and the public-model cover image.

Ports two JS call sites into one client:

- ``voice-lab/lib/ffmpeg-client.mjs`` — ``concatSegments``, ``toWav16kMono``, ``saveBase64Audio``,
  ``durationSeconds``, ``prepareForEmbedding``, ``makeCoverImage``.
- ``voice-lab/lib/internal/fish-tts-lib.mjs`` ``probeAudio`` — ffprobe metadata, then an ffmpeg
  raw-PCM hash and a ``volumedetect`` mean volume.

The argv strings are **not** re-derived here: the concat graph comes from
:func:`app.domain.voice.ffmpeg_args.build_concat_args`.

Differences from the JS, all deliberate:

- the binaries are settings (``FFMPEG_PATH``/``FFPROBE_PATH``, default ``ffmpeg``/``ffprobe``) and a
  missing one raises :class:`FfmpegMissingError` with a Korean message naming the setting, instead
  of a bare ``ENOENT``. ``probe_audio`` still swallows it into ``{available: false, reason: …}``
  with the same reason string the JS produced, so a recorded run looks identical;
- the drawtext font face is a setting (``FFMPEG_FONT_PATH``, default
  ``C:\\Windows\\Fonts\\malgunbd.ttf``) rather than a literal;
- every call has a timeout (the JS passed none for these), so a wedged encoder cannot pin a
  worker forever;
- ``duration_seconds`` is ``None`` rather than ``NaN`` when ffprobe reports no duration. JSON
  serialization turned the JS ``NaN`` into ``null`` anyway, so recorded output is unchanged.

Subprocesses run through ``asyncio``; nothing here blocks the event loop.
"""

import asyncio
import base64
import binascii
import json
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.domain.voice._js import is_finite, js_str, to_fixed, to_number
from app.domain.voice.ffmpeg_args import build_concat_args
from app.domain.voice.runtime_utils import sha256

# The JS reason string for a missing binary, kept verbatim so probe records compare equal.
PROBE_BINARY_MISSING_REASON = "FFmpeg/FFprobe를 찾지 못했습니다."
PCM_PROBE_REASON = "raw PCM은 별도 포맷 정보 없이 probe하지 않습니다."

# Encoding a handful of lines never takes minutes; a longer run means the encoder is wedged.
DEFAULT_TIMEOUT_SECONDS = 300.0
# Clips shorter than this carry too little voice to embed (ffmpeg-client.mjs prepareForEmbedding).
DEFAULT_MIN_SECONDS = 1.5

_MEAN_VOLUME = re.compile(r"mean_volume:\s*(-?[\d.]+) dB")

_PROBE_ENTRIES = "format=duration,bit_rate:stream=codec_name,sample_rate,channels,bit_rate"


class FfmpegError(RuntimeError):
    """ffmpeg or ffprobe refused the job, or could not be run at all."""

    def __init__(self, message: str, *, argv: Sequence[str] = (), stderr: str = "") -> None:
        super().__init__(message)
        self.argv = list(argv)
        self.stderr = stderr

    @property
    def message(self) -> str:
        return str(self)


class FfmpegMissingError(FfmpegError):
    """The configured binary is not on PATH (the JS ``ENOENT`` branch)."""


class FfmpegTimeoutError(FfmpegError):
    """The binary did not finish inside the call's timeout; it was killed."""


def missing_binary_message(binary: str, setting: str) -> str:
    return (
        f"{binary} 실행 파일을 찾지 못했습니다. "
        f"ffmpeg 를 설치하고 PATH 에 넣거나 {setting} 에 전체 경로를 지정하세요."
    )


@dataclass(frozen=True)
class CommandResult:
    """One finished subprocess. ``stdout``/``stderr`` are raw bytes, as the JS buffers were."""

    argv: list[str]
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")

    @property
    def stdout_text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")


CommandRunner = Callable[..., Awaitable[CommandResult]]


async def run_command(
    argv: Sequence[str], *, timeout: float | None = DEFAULT_TIMEOUT_SECONDS
) -> CommandResult:
    """Run ``argv`` off the event loop and collect both streams.

    A missing executable becomes :class:`FfmpegMissingError`; exceeding ``timeout`` kills the
    process and raises :class:`FfmpegTimeoutError`. A non-zero exit is *not* an error here — the
    caller decides (``probe_audio`` turns it into ``available: false``).
    """

    args = [str(part) for part in argv]
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, NotADirectoryError) as cause:
        raise FfmpegMissingError(str(cause), argv=args) from cause
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise FfmpegTimeoutError(
            f"{args[0]} 가 {timeout}초 안에 끝나지 않아 중단했습니다.", argv=args
        ) from None
    return CommandResult(args, process.returncode or 0, stdout, stderr)


def number_or_none(value: Any) -> float | None:
    """``Number.isFinite(n) ? n : null`` — ffprobe hands every field back as a string.

    An absent field arrives as ``None`` here (JS saw ``undefined``), which is not finite either.
    """

    if value is None:
        return None
    number = to_number(value)
    return number if is_finite(number) else None


def escape_drawtext_path(path: str) -> str:
    r"""Windows path -> the drawtext ``fontfile`` spelling (``C:\Windows\…`` -> ``C\:/Windows/…``).

    The JS embedded the escaped literal directly; the setting holds the plain path instead.
    """

    return path.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def save_base64_audio(base64_text: Any, output_path: Any) -> dict[str, Any]:
    """Decode and write. No subprocess, but it belongs with the other audio file writers."""

    target = Path(js_str(output_path))
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Node's Buffer.from(_, "base64") is forgiving; validate=False matches it closely enough.
        raw = base64.b64decode(js_str(base64_text), validate=False)
    except (binascii.Error, ValueError) as cause:
        raise FfmpegError(f"base64 오디오를 해석하지 못했습니다: {cause}") from cause
    if not raw:
        raise FfmpegError("base64 오디오가 비어 있습니다.")
    target.write_bytes(raw)
    return {"path": output_path, "bytes": len(raw)}


@dataclass
class FfmpegClient:
    """ffmpeg/ffprobe bound to configured binaries, a font face and a default timeout.

    ``run`` is injectable so tests can assert argv without a real encoder.
    """

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    font_path: str = r"C:\Windows\Fonts\malgunbd.ttf"
    timeout_seconds: float | None = DEFAULT_TIMEOUT_SECONDS
    run: CommandRunner = field(default=run_command)

    # -- process plumbing ---------------------------------------------------------------------

    async def _exec(
        self, binary: str, setting: str, args: Sequence[str], *, timeout: float | None = None
    ) -> CommandResult:
        try:
            return await self.run(
                [binary, *args],
                timeout=self.timeout_seconds if timeout is None else timeout,
            )
        except FfmpegMissingError as error:
            raise FfmpegMissingError(
                missing_binary_message(binary, setting), argv=error.argv
            ) from error

    async def _ffmpeg(self, args: Sequence[str], *, timeout: float | None = None) -> CommandResult:
        return await self._exec(self.ffmpeg_path, "FFMPEG_PATH", args, timeout=timeout)

    async def _ffprobe(self, args: Sequence[str], *, timeout: float | None = None) -> CommandResult:
        return await self._exec(self.ffprobe_path, "FFPROBE_PATH", args, timeout=timeout)

    @staticmethod
    def _check(result: CommandResult, what: str) -> CommandResult:
        if result.returncode != 0:
            stderr = result.stderr_text.strip()
            raise FfmpegError(
                f"{what} 실패 (exit {result.returncode})" + (f"\n{stderr}" if stderr else ""),
                argv=result.argv,
                stderr=result.stderr_text,
            )
        return result

    # -- conversion ---------------------------------------------------------------------------

    def save_base64_audio(self, base64_text: Any, output_path: Any) -> dict[str, Any]:
        """Module-level :func:`save_base64_audio`, reachable through the injected client."""

        return save_base64_audio(base64_text, output_path)

    async def concat_segments(self, audio_paths: Sequence[str], output_path: str) -> str:
        """Join the clips with ``LINE_GAP_SECONDS`` of silence between them."""

        args = build_concat_args(audio_paths, output_path)
        self._check(await self._ffmpeg(args), "오디오 결합")
        return output_path

    async def to_wav_16k_mono(self, input_path: str, output_path: str) -> str:
        """Normalize to the 16 kHz mono PCM wav the speaker embedder expects."""

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-hide_banner", "-loglevel", "error", "-y", "-i", str(input_path),
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(output_path),
        ]  # fmt: skip
        self._check(await self._ffmpeg(args), "wav 변환")
        return output_path

    async def make_cover_image(self, *, text: str, color: str, output_path: str) -> str:
        """512x512 PNG: flat colour plus a centred label (the public Fish model requires one)."""

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        drawtext = (
            f"drawtext=fontfile='{escape_drawtext_path(self.font_path)}':text='{text}'"
            ":fontsize=140:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2"
        )
        args = [
            "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=512x512:d=1",
            "-vf", drawtext, "-frames:v", "1", str(output_path),
        ]  # fmt: skip
        self._check(await self._ffmpeg(args), "커버 이미지 생성")
        return output_path

    # -- measurement --------------------------------------------------------------------------

    async def probe_audio(self, path: str) -> dict[str, Any]:
        """ffprobe metadata + raw-PCM sha256 + mean volume, or ``{available: false, reason}``.

        Never raises: the JS returned a reason instead, and every caller records the dict as-is.
        """

        if Path(js_str(path)).suffix.lower() == ".pcm":
            return {"available": False, "reason": PCM_PROBE_REASON}
        try:
            return await self._probe(js_str(path))
        except FfmpegMissingError:
            return {"available": False, "reason": PROBE_BINARY_MISSING_REASON}
        except FfmpegError as error:
            return {"available": False, "reason": error.message}

    async def _probe(self, path: str) -> dict[str, Any]:
        metadata_result = self._check(
            await self._ffprobe(
                ["-v", "error", "-show_entries", _PROBE_ENTRIES, "-of", "json", path]
            ),
            "ffprobe",
        )
        try:
            metadata = json.loads(metadata_result.stdout_text or "{}")
        except ValueError as cause:
            raise FfmpegError(f"ffprobe 출력이 JSON 이 아닙니다: {cause}") from cause
        if not isinstance(metadata, Mapping):
            metadata = {}

        pcm = self._check(
            await self._ffmpeg(
                ["-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "44100", "pipe:1"]
            ),
            "PCM 추출",
        )

        mean_volume_db: float | None = None
        try:
            volume = self._check(
                await self._ffmpeg(
                    ["-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"]
                ),
                "volumedetect",
            )
            match = _MEAN_VOLUME.search(volume.stderr_text)
            if match:
                mean_volume_db = to_number(match.group(1))
        except FfmpegError:
            # Volume measurement is best effort: the JS left mean_volume_db null and kept going.
            mean_volume_db = None

        fmt = metadata.get("format") or {}
        streams = metadata.get("streams") or []
        return {
            "available": True,
            "duration_seconds": number_or_none(fmt.get("duration") if fmt else None),
            "format_bit_rate": number_or_none(fmt.get("bit_rate") if fmt else None),
            "streams": [
                {
                    "codec": stream.get("codec_name"),
                    "sample_rate": number_or_none(stream.get("sample_rate")),
                    "channels": number_or_none(stream.get("channels")),
                    "bit_rate": number_or_none(stream.get("bit_rate")),
                }
                for stream in streams
            ],
            "pcm_sha256": sha256(pcm.stdout),
            "mean_volume_db": mean_volume_db,
        }

    async def duration_seconds(self, path: str) -> float | None:
        """Probe and return the duration, or ``None`` when it is unavailable or not finite."""

        probe = await self.probe_audio(path)
        if not probe.get("available"):
            return None
        return number_or_none(probe.get("duration_seconds"))

    async def prepare_for_embedding(
        self,
        clips: Iterable[Mapping[str, Any]],
        wav_dir: str,
        *,
        min_seconds: float = DEFAULT_MIN_SECONDS,
    ) -> dict[str, list[dict[str, Any]]]:
        """Convert each clip to 16 kHz mono wav and drop the ones shorter than ``min_seconds``."""

        directory = Path(wav_dir)
        directory.mkdir(parents=True, exist_ok=True)
        prepared: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for clip in clips:
            clip_id = clip["id"]
            wav_path = str(directory / f"{js_str(clip_id)}.wav")
            await self.to_wav_16k_mono(clip["source"], wav_path)
            duration = await self.duration_seconds(wav_path)
            if duration is not None and duration < min_seconds:
                skipped.append(
                    {
                        "id": clip_id,
                        "reason": f"too_short ({to_fixed(duration, 2)}s < {min_seconds}s)",
                    }
                )
                continue
            prepared.append(
                {
                    "id": clip_id,
                    "source": clip["source"],
                    "wav": wav_path,
                    "duration_s": duration,
                }
            )
        return {"prepared": prepared, "skipped": skipped}


def build_ffmpeg_client(settings: Any) -> FfmpegClient:
    """Assemble from :class:`app.config.Settings` (kept here so callers need no path knowledge)."""

    return FfmpegClient(
        ffmpeg_path=settings.ffmpeg_path_value,
        ffprobe_path=settings.ffprobe_path_value,
        font_path=settings.ffmpeg_font_path_value,
    )

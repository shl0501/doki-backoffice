"""app.media.ffmpeg — argv, timeouts, error mapping and the probe record.

The subprocess is stubbed everywhere except the last test, which needs a real ffmpeg and skips
without one (this machine has none).
"""

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from app.config import (
    DEFAULT_FFMPEG_FONT_PATH,
    DEFAULT_FFMPEG_PATH,
    DEFAULT_FFPROBE_PATH,
    Settings,
)
from app.domain.voice.ffmpeg_args import build_concat_args
from app.media.ffmpeg import (
    DEFAULT_TIMEOUT_SECONDS,
    PCM_PROBE_REASON,
    PROBE_BINARY_MISSING_REASON,
    CommandResult,
    FfmpegClient,
    FfmpegError,
    FfmpegMissingError,
    FfmpegTimeoutError,
    build_ffmpeg_client,
    escape_drawtext_path,
    number_or_none,
    run_command,
    save_base64_audio,
)

PROBE_JSON = json.dumps(
    {
        "streams": [
            {
                "codec_name": "mp3",
                "sample_rate": "44100",
                "channels": 1,
                "bit_rate": "128000",
            }
        ],
        "format": {"duration": "1.512", "bit_rate": "129000"},
    }
)

VOLUME_STDERR = (
    "[Parsed_volumedetect_0 @ 000001] n_samples: 66150\n"
    "[Parsed_volumedetect_0 @ 000001] mean_volume: -20.5 dB\n"
    "[Parsed_volumedetect_0 @ 000001] max_volume: -1.0 dB\n"
)


class StubRunner:
    """Records ``(argv, timeout)`` and replays queued results (or a default success)."""

    def __init__(self, *results: CommandResult | BaseException) -> None:
        self.queue: list[CommandResult | BaseException] = list(results)
        self.calls: list[tuple[list[str], float | None]] = []

    async def __call__(
        self, argv: Sequence[str], *, timeout: float | None = None
    ) -> CommandResult:
        args = [str(part) for part in argv]
        self.calls.append((args, timeout))
        if not self.queue:
            return CommandResult(args, 0, b"", b"")
        nxt = self.queue.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return CommandResult(args, nxt.returncode, nxt.stdout, nxt.stderr)

    @property
    def argvs(self) -> list[list[str]]:
        return [argv for argv, _ in self.calls]


def ok(stdout: bytes = b"", stderr: bytes = b"") -> CommandResult:
    return CommandResult([], 0, stdout, stderr)


def failed(code: int = 1, stderr: bytes = b"boom") -> CommandResult:
    return CommandResult([], code, b"", stderr)


def probe_results(
    *, metadata: str = PROBE_JSON, volume: bytes = VOLUME_STDERR.encode()
) -> list[CommandResult]:
    return [ok(metadata.encode()), ok(b"RAWPCM"), ok(stderr=volume)]


def client(runner: StubRunner, **kwargs: Any) -> FfmpegClient:
    return FfmpegClient(run=runner, **kwargs)


# ----- argv ------------------------------------------------------------------------------------


async def test_concat_uses_the_domain_arg_builder() -> None:
    runner = StubRunner()
    out = await client(runner).concat_segments(["a.mp3", "b.mp3"], "joined.mp3")

    assert out == "joined.mp3"
    assert runner.argvs == [["ffmpeg", *build_concat_args(["a.mp3", "b.mp3"], "joined.mp3")]]
    # The inter-line gap is the domain constant, not a literal re-derived here.
    assert "0.12" in runner.argvs[0]


async def test_concat_rejects_an_empty_input_list_before_spawning() -> None:
    runner = StubRunner()
    with pytest.raises(Exception, match="결합할 오디오 파일이 없습니다."):
        await client(runner).concat_segments([], "joined.mp3")
    assert runner.calls == []


async def test_to_wav_16k_mono_argv_and_parent_directory(tmp_path: Path) -> None:
    runner = StubRunner()
    target = tmp_path / "nested" / "clip.wav"
    out = await client(runner).to_wav_16k_mono("input.mp3", str(target))

    assert out == str(target)
    assert target.parent.is_dir()
    assert runner.argvs == [
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "input.mp3",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(target),
        ]
    ]  # fmt: skip


async def test_cover_image_argv_escapes_the_configured_font(tmp_path: Path) -> None:
    runner = StubRunner()
    target = tmp_path / "cover.png"
    await client(runner, font_path=r"C:\Windows\Fonts\malgunbd.ttf").make_cover_image(
        text="봄", color="#123456", output_path=str(target)
    )

    argv = runner.argvs[0]
    assert argv[:9] == [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=#123456:s=512x512:d=1",
    ]  # fmt: skip
    # The JS hard-coded exactly this escaped spelling.
    assert argv[10] == (
        r"drawtext=fontfile='C\:/Windows/Fonts/malgunbd.ttf':text='봄'"
        ":fontsize=140:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2"
    )
    assert argv[11:] == ["-frames:v", "1", str(target)]


def test_escape_drawtext_path_handles_separators_and_quotes() -> None:
    assert escape_drawtext_path(r"C:\Windows\Fonts\malgunbd.ttf") == (
        r"C\:/Windows/Fonts/malgunbd.ttf"
    )
    assert escape_drawtext_path("/usr/share/fonts/x.ttf") == "/usr/share/fonts/x.ttf"
    assert escape_drawtext_path("/tmp/it's.ttf") == r"/tmp/it\'s.ttf"


# ----- timeouts and failures -------------------------------------------------------------------


async def test_every_call_carries_the_client_timeout() -> None:
    runner = StubRunner(*probe_results())
    await client(runner).probe_audio("clip.mp3")
    assert [timeout for _, timeout in runner.calls] == [DEFAULT_TIMEOUT_SECONDS] * 3


async def test_the_timeout_is_configurable() -> None:
    runner = StubRunner()
    await client(runner, timeout_seconds=12.5).to_wav_16k_mono("a.mp3", "a.wav")
    assert runner.calls[0][1] == 12.5


async def test_a_nonzero_exit_names_the_step_and_keeps_stderr() -> None:
    runner = StubRunner(failed(2, "인코더 오류".encode()))
    with pytest.raises(FfmpegError) as caught:
        await client(runner).to_wav_16k_mono("a.mp3", "a.wav")
    assert "wav 변환 실패 (exit 2)" in str(caught.value)
    assert "인코더 오류" in caught.value.stderr


async def test_a_missing_ffmpeg_names_the_setting() -> None:
    runner = StubRunner(FfmpegMissingError("No such file"))
    with pytest.raises(FfmpegMissingError) as caught:
        await client(runner).to_wav_16k_mono("a.mp3", "a.wav")
    message = str(caught.value)
    assert "ffmpeg 실행 파일을 찾지 못했습니다." in message
    assert "FFMPEG_PATH" in message


async def test_a_missing_ffprobe_names_its_own_setting() -> None:
    runner = StubRunner(FfmpegMissingError("No such file"))
    ffmpeg = client(runner, ffprobe_path="ffprobe")
    with pytest.raises(FfmpegMissingError) as caught:
        await ffmpeg._probe("clip.mp3")
    assert "FFPROBE_PATH" in str(caught.value)


async def test_run_command_reports_a_missing_binary_as_missing() -> None:
    with pytest.raises(FfmpegMissingError):
        await run_command(["definitely-not-a-real-binary-xyz", "-version"], timeout=5)


async def test_run_command_kills_a_wedged_process() -> None:
    import sys

    with pytest.raises(FfmpegTimeoutError):
        await run_command([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


# ----- probe -----------------------------------------------------------------------------------


async def test_probe_skips_raw_pcm_without_spawning() -> None:
    runner = StubRunner()
    assert await client(runner).probe_audio("clip.PCM") == {
        "available": False,
        "reason": PCM_PROBE_REASON,
    }
    assert runner.calls == []


async def test_probe_returns_the_js_record_shape() -> None:
    runner = StubRunner(*probe_results())
    record = await client(runner).probe_audio("clip.mp3")

    assert record == {
        "available": True,
        "duration_seconds": 1.512,
        "format_bit_rate": 129000,
        "streams": [
            {"codec": "mp3", "sample_rate": 44100, "channels": 1, "bit_rate": 128000}
        ],
        # sha256("RAWPCM")
        "pcm_sha256": "7f0611775a8cda9bdddd0ba9b76ffcea33383824637f252476e0c83405f8b381",
        "mean_volume_db": -20.5,
    }
    assert runner.argvs[0] == [
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,bit_rate:stream=codec_name,sample_rate,channels,bit_rate",
        "-of", "json", "clip.mp3",
    ]  # fmt: skip
    assert runner.argvs[1] == [
        "ffmpeg", "-v", "error", "-i", "clip.mp3",
        "-f", "s16le", "-ac", "1", "-ar", "44100", "pipe:1",
    ]  # fmt: skip
    assert runner.argvs[2] == [
        "ffmpeg", "-hide_banner", "-i", "clip.mp3", "-af", "volumedetect", "-f", "null", "-",
    ]  # fmt: skip


async def test_probe_leaves_mean_volume_null_when_volumedetect_fails() -> None:
    runner = StubRunner(ok(PROBE_JSON.encode()), ok(b"RAWPCM"), failed())
    record = await client(runner).probe_audio("clip.mp3")
    assert record["available"] is True
    assert record["mean_volume_db"] is None


async def test_probe_leaves_mean_volume_null_when_the_line_is_absent() -> None:
    runner = StubRunner(*probe_results(volume=b"no volume line here"))
    assert (await client(runner).probe_audio("clip.mp3"))["mean_volume_db"] is None


async def test_probe_reports_missing_binaries_with_the_js_reason() -> None:
    runner = StubRunner(FfmpegMissingError("No such file"))
    assert await client(runner).probe_audio("clip.mp3") == {
        "available": False,
        "reason": PROBE_BINARY_MISSING_REASON,
    }


async def test_probe_reports_a_failed_ffprobe_as_a_reason_not_an_exception() -> None:
    runner = StubRunner(failed(1, b"moov atom not found"))
    record = await client(runner).probe_audio("clip.mp3")
    assert record["available"] is False
    assert "moov atom not found" in record["reason"]


async def test_probe_absent_fields_become_null_not_zero() -> None:
    runner = StubRunner(*probe_results(metadata=json.dumps({"format": {}, "streams": []})))
    record = await client(runner).probe_audio("clip.mp3")
    assert record["duration_seconds"] is None
    assert record["format_bit_rate"] is None
    assert record["streams"] == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [("44100", 44100), ("1.5", 1.5), ("N/A", None), (None, None), ("", 0)],
)
def test_number_or_none(value: Any, expected: Any) -> None:
    assert number_or_none(value) == expected


# ----- duration and preparation ----------------------------------------------------------------


async def test_duration_seconds_reads_the_probe() -> None:
    runner = StubRunner(*probe_results())
    assert await client(runner).duration_seconds("clip.mp3") == 1.512


async def test_duration_seconds_is_none_when_the_probe_is_unavailable() -> None:
    runner = StubRunner(FfmpegMissingError("No such file"))
    assert await client(runner).duration_seconds("clip.mp3") is None


async def test_prepare_for_embedding_skips_short_clips(tmp_path: Path) -> None:
    long_probe = probe_results(metadata=json.dumps({"format": {"duration": "2.4"}}))
    short_probe = probe_results(metadata=json.dumps({"format": {"duration": "0.867"}}))
    runner = StubRunner(ok(), *long_probe, ok(), *short_probe)
    wav_dir = tmp_path / "wav"

    result = await client(runner).prepare_for_embedding(
        [{"id": "a", "source": "a.mp3"}, {"id": "b", "source": "b.mp3"}], str(wav_dir)
    )

    assert result["prepared"] == [
        {"id": "a", "source": "a.mp3", "wav": str(wav_dir / "a.wav"), "duration_s": 2.4}
    ]
    # The reason string keeps the JS toFixed(2) spelling.
    assert result["skipped"] == [{"id": "b", "reason": "too_short (0.87s < 1.5s)"}]


async def test_prepare_for_embedding_keeps_clips_whose_duration_is_unknown(
    tmp_path: Path,
) -> None:
    runner = StubRunner(ok(), FfmpegMissingError("No such file"))
    result = await client(runner).prepare_for_embedding(
        [{"id": "a", "source": "a.mp3"}], str(tmp_path)
    )
    assert result["skipped"] == []
    assert result["prepared"][0]["duration_s"] is None


# ----- base64 ------------------------------------------------------------------------------------


def test_save_base64_audio_writes_the_bytes(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "clip.mp3"
    assert save_base64_audio("aGVsbG8=", str(target)) == {"path": str(target), "bytes": 5}
    assert target.read_bytes() == b"hello"


def test_save_base64_audio_rejects_empty_audio(tmp_path: Path) -> None:
    with pytest.raises(FfmpegError, match="base64 오디오가 비어 있습니다."):
        save_base64_audio("", str(tmp_path / "clip.mp3"))


# ----- assembly ----------------------------------------------------------------------------------


def test_build_ffmpeg_client_uses_the_defaults() -> None:
    ffmpeg = build_ffmpeg_client(Settings())
    assert ffmpeg.ffmpeg_path == DEFAULT_FFMPEG_PATH
    assert ffmpeg.ffprobe_path == DEFAULT_FFPROBE_PATH
    assert ffmpeg.font_path == DEFAULT_FFMPEG_FONT_PATH


def test_build_ffmpeg_client_honours_the_settings() -> None:
    settings = Settings(
        ffmpeg_path=r"D:\tools\ffmpeg.exe",
        ffprobe_path=r"D:\tools\ffprobe.exe",
        ffmpeg_font_path=r"D:\fonts\x.ttf",
    )
    ffmpeg = build_ffmpeg_client(settings)
    assert ffmpeg.ffmpeg_path == r"D:\tools\ffmpeg.exe"
    assert ffmpeg.ffprobe_path == r"D:\tools\ffprobe.exe"
    assert ffmpeg.font_path == r"D:\fonts\x.ttf"


# ----- the one test that needs a real encoder ----------------------------------------------------


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)
async def test_real_ffmpeg_converts_and_probes(tmp_path: Path) -> None:
    ffmpeg = FfmpegClient()
    source = tmp_path / "tone.wav"
    await ffmpeg.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
            str(source),
        ],  # fmt: skip
        timeout=60,
    )

    wav = tmp_path / "out" / "tone16k.wav"
    await ffmpeg.to_wav_16k_mono(str(source), str(wav))
    assert wav.exists()

    probe = await ffmpeg.probe_audio(str(wav))
    assert probe["available"] is True
    assert probe["duration_seconds"] == pytest.approx(2.0, abs=0.1)
    assert probe["streams"][0]["sample_rate"] == 16000
    assert probe["streams"][0]["channels"] == 1
    assert len(probe["pcm_sha256"]) == 64

    assert await ffmpeg.duration_seconds(str(wav)) == pytest.approx(2.0, abs=0.1)

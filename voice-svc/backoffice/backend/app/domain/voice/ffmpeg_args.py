"""Pure ffmpeg argument builders (execution lives in app.media.ffmpeg).

Source: voice-lab/lib/ffmpeg-client.mjs (buildConcatArgs, safeFileId).
"""

import re
from collections.abc import Sequence
from typing import Any

from ._js import js_str, number_to_string
from .audio import LINE_GAP_SECONDS
from .errors import VoiceDomainError

_SAFE = re.compile(r"[A-Za-z0-9_-]")


def build_concat_args(
    audio_paths: Sequence[str], output_path: str, gap_seconds: float = LINE_GAP_SECONDS
) -> list[str]:
    """Concat inputs with ``gap_seconds`` of silence between consecutive files."""

    if not isinstance(audio_paths, list | tuple) or len(audio_paths) == 0:
        raise VoiceDomainError("결합할 오디오 파일이 없습니다.")
    args = ["-hide_banner", "-loglevel", "error", "-y"]
    labels = []
    input_index = 0
    for index, path in enumerate(audio_paths):
        args += ["-i", path]
        labels.append(f"[{input_index}:a]")
        input_index += 1
        if index < len(audio_paths) - 1:
            args += [
                "-f",
                "lavfi",
                "-t",
                number_to_string(gap_seconds),
                "-i",
                "anullsrc=r=44100:cl=mono",
            ]
            labels.append(f"[{input_index}:a]")
            input_index += 1
    args += [
        "-filter_complex",
        f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[out]",
        "-map", "[out]", "-ar", "44100", "-ac", "1", "-b:a", "128k", output_path,
    ]  # fmt: skip
    return args


def safe_file_id(value: Any) -> str:
    """Safe file id: non ``[A-Za-z0-9_-]`` UTF-16 units -> ``_``, max 80, else ``clip``."""

    out = []
    for char in js_str(value):
        if _SAFE.fullmatch(char):
            out.append(char)
        else:
            out.append("__" if ord(char) > 0xFFFF else "_")
    return "".join(out)[:80] or "clip"

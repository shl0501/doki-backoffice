"""Object keys the repositories write under, and the object-name guard."""

from urllib.parse import unquote

from app.domain.js_values import js_string

DEFAULT_CONTENT_TYPE = "application/octet-stream"
GENERATION_JOB_PREFIX = "generation-jobs/"
VOICE_DESIGN_PREFIX = "voice-designs/"

# Call-audio key extension by content type. Unknown types get no extension.
AUDIO_EXTENSIONS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/opus": "opus",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
}


def content_type_or_default(content_type: str | None) -> str:
    """``contentType || "application/octet-stream"``."""

    return content_type or DEFAULT_CONTENT_TYPE


def audio_extension(content_type: str | None) -> str | None:
    media_type = content_type_or_default(content_type).split(";")[0].strip().lower()
    return AUDIO_EXTENSIONS.get(media_type)


def call_audio_key(
    run_id: str, repetition: object, letter: object, line_index: object, content_type: str | None
) -> str:
    """``runs/<run-id>/calls/<rep>-<letter>-<line>[.<ext>]``."""

    base = (
        f"runs/{run_id}/calls/{js_string(repetition)}-{js_string(letter)}-{js_string(line_index)}"
    )
    extension = audio_extension(content_type)
    return f"{base}.{extension}" if extension else base


def run_output_key(run_id: str, name: str) -> str:
    return f"runs/{run_id}/outputs/{name}"


def generation_job_asset_key(job_id: str, name: str) -> str:
    return f"{GENERATION_JOB_PREFIX}{job_id}/{name}"


def _has_path_characters(value: str) -> bool:
    return "/" in value or "\\" in value or ".." in value


def is_unsafe_object_name(name: object) -> bool:
    """Empty, or a ``/``, ``\\`` or ``..`` either as given or after one more URL-decoding pass."""

    if not isinstance(name, str) or not name:
        return True
    return _has_path_characters(name) or _has_path_characters(unquote(name))


def voice_design_candidate_key(
    design_id: str, round_number: int, index: int, content_type: str
) -> str:
    """``voice-designs/<design>/r<round>-c<index>.<ext>`` — one object per candidate, never
    overwritten."""

    extension = audio_extension(content_type) or "bin"
    return f"{VOICE_DESIGN_PREFIX}{design_id}/r{round_number}-c{index}.{extension}"


def sniff_audio_content_type(data: bytes) -> str:
    """The container by its first bytes. Fish's voice-design answer does not name the format.

    RIFF…WAVE → ``audio/wav``; an ID3 tag or an MPEG frame sync → ``audio/mpeg``; anything else is
    ``application/octet-stream`` (still stored and playable where the browser can tell).
    """

    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    return DEFAULT_CONTENT_TYPE

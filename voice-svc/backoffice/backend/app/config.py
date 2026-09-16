"""Environment-backed settings for the voice backoffice backend.

Env files are loaded the way the legacy ``backoffice/backend/lib/runtime.mjs`` ``loadRepoEnv`` did:

- files live in the repository root (``voice-svc/``);
- with ``APP_ENV`` set, ``.env.<APP_ENV>`` is read first and ``.env`` second, otherwise only
  ``.env``;
- a key already present in the process environment is never overwritten, so the shell wins and
  the first file loaded wins over later ones (like Node's ``process.loadEnvFile``);
- a missing file is skipped, and a missing profile file only logs a warning.

The file syntax follows Node's dotenv parser (``src/node_dotenv.cc``) so existing ``.env`` files
resolve to the same values under both runtimes.
"""

import logging
import os
from collections.abc import MutableMapping
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

_PARENTS = Path(__file__).resolve().parents
# app/config.py -> app -> backend -> backoffice -> voice-svc. Inside the API image the module sits
# at /app/app/config.py with fewer ancestors; fall back to the filesystem root (no .env there).
REPO_ROOT = _PARENTS[3] if len(_PARENTS) > 3 else _PARENTS[-1]

DEFAULT_ALLOWED_ORIGIN = "http://localhost:5173"
DEFAULT_PORT = 8788
# Connections per process. The legacy node-postgres pool was hard-coded to 2.
DEFAULT_DATABASE_POOL_SIZE = 5
DEFAULT_S3_REGION = "us-east-1"

# Runtime scratch (state/, runs/, results/, the Hugging Face cache) lives outside the source tree.
DEFAULT_WORK_ROOT_NAME = ".voice-work"
# Media binaries are looked up on PATH unless an absolute path is configured.
DEFAULT_FFMPEG_PATH = "ffmpeg"
DEFAULT_FFPROBE_PATH = "ffprobe"
# The cover image the public Fish model requires; the legacy JS hard-coded this exact face.
DEFAULT_FFMPEG_FONT_PATH = r"C:\Windows\Fonts\malgunbd.ttf"
# Directory name under the work root for the speechbrain/Hugging Face checkpoints.
DEFAULT_ML_CACHE_NAME = "hf-cache"

_TRIM = " \n\t\r"


def parse_env_text(text: str) -> dict[str, str]:
    """Parse dotenv content exactly like Node's ``Dotenv::ParseContent`` (last duplicate wins)."""

    store: dict[str, str] = {}
    content = text.replace("\r", "").strip(_TRIM)
    while content:
        if content[0] in "\n#":
            newline = content.find("\n")
            content = content[newline + 1 :] if newline != -1 else ""
            continue

        separator = next((i for i, ch in enumerate(content) if ch in "=\n"), -1)
        if separator == -1 or content[separator] == "\n":
            newline = content.find("\n")
            if newline != -1:
                content = content[newline + 1 :].strip(_TRIM)
                continue
            break

        key = content[:separator].strip(_TRIM)
        content = content[separator + 1 :]
        if not content or content[0] == "\n":
            store[key] = ""
            continue
        content = content.strip(_TRIM)

        if not key:
            newline = content.find("\n")
            if newline != -1:
                content = content[newline + 1 :].strip(_TRIM)
                continue
            break

        if key.startswith("export "):
            key = key[len("export ") :].strip(_TRIM)

        if not content or content[0] == "\n":
            store[key] = ""
            continue
        content = content.strip(_TRIM)

        quote = content[0]
        if quote == '"':
            closing = content.find(quote, 1)
            if closing != -1:
                store[key] = content[1:closing].replace("\\n", "\n")
                newline = content.find("\n", closing + 1)
                content = content[newline + 1 :] if newline != -1 else ""
                continue

        if quote in "'\"`":
            closing = content.find(quote, 1)
            if closing == -1:
                newline = content.find("\n")
                if newline == -1:
                    store[key] = content
                    break
                store[key] = content[:newline]
                content = content[newline:]
            else:
                store[key] = content[1:closing]
                newline = content.find("\n", closing + 1)
                content = content[newline + 1 :] if newline != -1 else ""
        else:
            newline = content.find("\n")
            line = content[:newline] if newline != -1 else content
            comment = line.find("#")
            if comment != -1:
                line = line[:comment]
            store[key] = line.strip(_TRIM)
            content = content[newline + 1 :] if newline != -1 else ""

        content = content.strip(_TRIM)
    return store


def load_repo_env(
    repo_root: Path | str = REPO_ROOT,
    environ: MutableMapping[str, str] | None = None,
) -> list[str]:
    """Overlay ``.env.<APP_ENV>`` then ``.env`` onto ``environ`` without overwriting keys.

    Returns the file names that were loaded, in load order.
    """

    env = os.environ if environ is None else environ
    profile = env.get("APP_ENV")
    names = [f".env.{profile}", ".env"] if profile else [".env"]
    loaded: list[str] = []
    for name in names:
        try:
            text = (Path(repo_root) / name).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        for key, value in parse_env_text(text).items():
            if not key or key in env:
                continue
            try:
                env[key] = value
            except ValueError:
                # A name the operating system refuses as an environment variable.
                continue
        loaded.append(name)
    if profile and f".env.{profile}" not in loaded:
        logger.warning(
            "APP_ENV=%s 인데 .env.%s 파일이 없습니다. .env만 사용합니다.", profile, profile
        )
    return loaded


def parse_allowed_origins(raw: str | None) -> list[str]:
    """Comma-separated origin list, trimmed, empty entries dropped (legacy ``cors.mjs``)."""

    return [entry.strip() for entry in str(raw or "").split(",") if entry.strip()]


def database_url_password(url: str | None) -> str | None:
    """The password embedded in a database URL (for log redaction only)."""

    if not url:
        return None
    try:
        password = urlsplit(url).password
    except ValueError:
        return None
    return unquote(password) if password else None


def _secret(value: SecretStr | None) -> str | None:
    """The secret's value, with empty treated as unset (legacy ``Boolean(env.X)``)."""

    raw = value.get_secret_value() if value is not None else None
    return raw or None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    # Empty or unset disables the Bearer check (local only; the app warns at startup).
    api_token: str | None = Field(default=None, repr=False)
    # Explicit allowlist. Unset means the Vite dev origin; set-but-empty means no origin.
    allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [DEFAULT_ALLOWED_ORIGIN]
    )
    port: int = DEFAULT_PORT

    # Storage (legacy store/pg-catalog.mjs and store/object-store.mjs). Empty counts as unset.
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=DEFAULT_DATABASE_POOL_SIZE, ge=1, le=100)
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_endpoint: str | None = None
    # Only the exact string "true" enables path-style addressing (legacy `=== "true"`).
    s3_force_path_style: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None

    # Outbound clients (legacy adapters/voice-svc.mjs, adapters/fish-tts.mjs and the voice-lab
    # clients). Empty counts as unset, like the legacy `process.env.X || fallback`.
    # Product API base: VOICE_SVC_BASE wins, EMOTION_VOICE_SERVER is the older name.
    voice_svc_base: str | None = None
    emotion_voice_server: str | None = None
    # Product API token; falls back to API_TOKEN (the product accepts it while it has no separate
    # backoffice token). app.clients.components warns at startup when it has to fall back.
    voice_svc_backoffice_token: SecretStr | None = None
    # The one paid key this backend holds: without it candidate audition answers 503.
    fish_audio_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    # Backoffice api-svc admin app, for the retire guard's character lookup.
    # Same env names as chat-svc.
    api_svc_base_url: str | None = None
    api_svc_admin_token: SecretStr | None = None

    # Runtime scratch root. Unset means `<repo root>/.voice-work` (gitignored).
    voice_work_root: str | None = None
    # Media binaries (app.media.ffmpeg). Bare names are resolved on PATH.
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    ffmpeg_font_path: str | None = None
    # Speaker-embedding checkpoint cache (app.ml). Unset means `<work root>/hf-cache`.
    voice_ml_cache_dir: str | None = None

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_allowed_origins(cls, value: object) -> object:
        if value is None or isinstance(value, str):
            return parse_allowed_origins(value)
        if isinstance(value, list | tuple):
            return [str(entry).strip() for entry in value if str(entry).strip()]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def _reject_wildcard_origin(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("ALLOWED_ORIGINS must list explicit origins; '*' is not allowed")
        return value

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_token)

    @property
    def database_url_value(self) -> str | None:
        return _secret(self.database_url)

    @property
    def has_database_config(self) -> bool:
        return self.database_url_value is not None

    @property
    def has_object_store_config(self) -> bool:
        return bool(self.s3_bucket)

    @property
    def s3_region_value(self) -> str:
        return self.s3_region or DEFAULT_S3_REGION

    @property
    def s3_endpoint_value(self) -> str | None:
        return self.s3_endpoint or None

    @property
    def s3_path_style(self) -> bool:
        return self.s3_force_path_style == "true"

    @property
    def s3_access_key_id_value(self) -> str | None:
        return _secret(self.s3_access_key_id)

    @property
    def s3_secret_access_key_value(self) -> str | None:
        return _secret(self.s3_secret_access_key)

    @property
    def voice_svc_backoffice_token_value(self) -> str | None:
        return _secret(self.voice_svc_backoffice_token)

    @property
    def fish_audio_api_key_value(self) -> str | None:
        return _secret(self.fish_audio_api_key)

    @property
    def openai_api_key_value(self) -> str | None:
        return _secret(self.openai_api_key)

    @property
    def api_svc_admin_token_value(self) -> str | None:
        return _secret(self.api_svc_admin_token)

    @property
    def has_api_svc_config(self) -> bool:
        return bool(self.api_svc_base_url and self.api_svc_admin_token_value)

    @property
    def work_root(self) -> Path:
        """``VOICE_WORK_ROOT`` or ``<repo root>/.voice-work``, as an absolute path."""

        raw = (self.voice_work_root or "").strip()
        if not raw:
            return REPO_ROOT / DEFAULT_WORK_ROOT_NAME
        return Path(raw).expanduser().absolute()

    @property
    def ffmpeg_path_value(self) -> str:
        return (self.ffmpeg_path or "").strip() or DEFAULT_FFMPEG_PATH

    @property
    def ffprobe_path_value(self) -> str:
        return (self.ffprobe_path or "").strip() or DEFAULT_FFPROBE_PATH

    @property
    def ffmpeg_font_path_value(self) -> str:
        return (self.ffmpeg_font_path or "").strip() or DEFAULT_FFMPEG_FONT_PATH

    @property
    def ml_cache_dir(self) -> Path:
        """``VOICE_ML_CACHE_DIR`` or ``<work root>/hf-cache``."""

        raw = (self.voice_ml_cache_dir or "").strip()
        if not raw:
            return self.work_root / DEFAULT_ML_CACHE_NAME
        return Path(raw).expanduser().absolute()

    def secret_values(self) -> list[str]:
        """Configured secret values, for redacting logs. Never log or return these elsewhere."""

        database_url = self.database_url_value
        candidates = (
            self.api_token,
            database_url,
            database_url_password(database_url),
            self.s3_access_key_id_value,
            self.s3_secret_access_key_value,
            self.voice_svc_backoffice_token_value,
            self.fish_audio_api_key_value,
            self.openai_api_key_value,
            self.api_svc_admin_token_value,
        )
        return [value for value in candidates if value]


@lru_cache
def get_settings() -> Settings:
    load_repo_env(REPO_ROOT)
    return Settings()

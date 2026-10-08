"""Environment-backed settings for the independent chat authoring service."""

import re
from functools import lru_cache

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
MIN_JWT_SECRET_LENGTH = 32
CONTENT_ENVIRONMENT = re.compile(r"[a-z][a-z0-9-]{0,63}")
ADMIN_DATABASE_ROLE = "rqc_admin"
CONTENT_DATABASE_ROLE = "rqc_content"
POSTGRESQL_DEFAULT_PORT = 5432
DATABASE_QUERY_OPTIONS = {"ssl": frozenset({"require", "verify-ca", "verify-full"})}


def _database_identity(value: str, variable: str) -> tuple[tuple[str, str, int, str], str]:
    """Return a password-free normalized deployment identity for a PostgreSQL DSN."""

    try:
        url = make_url(value)
        unsupported_options = set(url.query).difference(DATABASE_QUERY_OPTIONS)
        if unsupported_options:
            raise ValueError
        for option, allowed_values in DATABASE_QUERY_OPTIONS.items():
            if option not in url.query:
                continue
            option_value = url.query[option]
            if not isinstance(option_value, str) or option_value not in allowed_values:
                raise ValueError
        family = url.drivername.partition("+")[0].casefold()
        if family == "postgres":
            family = "postgresql"
        host = (url.host or "").casefold().rstrip(".")
        port = url.port or POSTGRESQL_DEFAULT_PORT
        database = url.database or ""
        username = url.username or ""
    except (ArgumentError, TypeError, ValueError):
        raise ValueError(f"{variable} must be a valid PostgreSQL URL") from None
    if family != "postgresql" or not host or not database or not username:
        raise ValueError(f"{variable} must be a valid PostgreSQL URL")
    return (family, host, port, database), username


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "backoffice-chat-svc"
    debug: bool = False
    admin_database_url: str
    content_database_url: str
    content_environment: str
    expected_alembic_revision: str = "0028_authoring_project_locale"
    api_svc_base_url: str
    api_svc_admin_token: str
    jwt_secret: str = DEV_JWT_SECRET
    allowed_hosts: str = ""
    admin_bootstrap_owner_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "RQC_ADMIN_BOOTSTRAP_OWNER_ID",
            "admin_bootstrap_owner_id",
        ),
    )

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @model_validator(mode="after")
    def validate_deployment(self) -> "Settings":
        if CONTENT_ENVIRONMENT.fullmatch(self.content_environment) is None:
            raise ValueError("CONTENT_ENVIRONMENT must be a canonical environment name")
        admin_target, admin_role = _database_identity(self.admin_database_url, "ADMIN_DATABASE_URL")
        content_target, content_role = _database_identity(
            self.content_database_url, "CONTENT_DATABASE_URL"
        )
        if admin_target != content_target:
            raise ValueError(
                "ADMIN_DATABASE_URL and CONTENT_DATABASE_URL must target "
                "the same PostgreSQL database"
            )
        if admin_role != ADMIN_DATABASE_ROLE or content_role != CONTENT_DATABASE_ROLE:
            raise ValueError(
                "DATABASE_URL values must use distinct rqc_admin and rqc_content roles"
            )
        if self.debug:
            return self
        if not self.admin_database_url.strip():
            raise ValueError("ADMIN_DATABASE_URL must be set in production")
        if not self.content_database_url.strip():
            raise ValueError("CONTENT_DATABASE_URL must be set in production")
        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError("JWT_SECRET must be unique and at least 32 characters in production")
        if not self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS must be set in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

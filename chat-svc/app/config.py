"""Environment-backed settings for the independent chat authoring service."""

import re
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
MIN_JWT_SECRET_LENGTH = 32
CONTENT_ENVIRONMENT = re.compile(r"[a-z][a-z0-9-]{0,63}")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "backoffice-chat-svc"
    debug: bool = True
    admin_database_url: str
    content_database_url: str
    content_environment: str
    expected_alembic_revision: str = "0004_authoring_workspace"
    api_svc_base_url: str
    api_svc_admin_token: str
    jwt_secret: str = DEV_JWT_SECRET
    allowed_hosts: str = ""

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @model_validator(mode="after")
    def validate_deployment(self) -> "Settings":
        if CONTENT_ENVIRONMENT.fullmatch(self.content_environment) is None:
            raise ValueError("CONTENT_ENVIRONMENT must be a canonical environment name")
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

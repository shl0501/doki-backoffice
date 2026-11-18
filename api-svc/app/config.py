"""백오피스 전용 설정 — api-svc `Settings` 의 어드민 필요분만 남긴 슬림판.

api-svc 와 같은 DB·S3 를 쓰지만 설정은 공유하지 않는다. 어드민 토큰은 이 앱이
발급하고 이 앱만 검증하므로 JWT_SECRET 을 api-svc 와 맞출 필요가 없다(별도 값 권장).
"""

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
MIN_JWT_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "dokilabs-backoffice"
    debug: bool = True

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: str = "password"
    postgres_db: str = "dokilabs"

    # Dashboard uses a separate PostgreSQL role with SELECT only. Host and DB
    # default to the platform database; credentials must differ in production.
    reporting_postgres_user: str = ""
    reporting_postgres_password: str = ""
    # Separate, SELECT-only account for chat-svc runtime transcripts.
    chat_db_host: str = ""
    chat_db_port: int = 5432
    chat_db_name: str = "chat"
    chat_db_reader_user: str = ""
    chat_db_reader_password: str = ""

    # Optional GA4 raw-event reader. Uses Google Application Default Credentials;
    # no credentials or analytics events are stored in the service database.
    analytics_workload_provider: str = ""
    analytics_service_account: str = ""
    analytics_bigquery_enabled: bool = False
    analytics_bigquery_project: str = "example-gcp-project"
    analytics_bigquery_dataset: str = "analytics_551192403"
    analytics_bigquery_location: str = ""
    analytics_bigquery_max_bytes: int = Field(268435456, ge=10485760, le=1073741824)

    jwt_secret: str = DEV_JWT_SECRET
    cors_origins: str = ""
    allowed_hosts: str = ""

    # 관리자 페이지 로그인 비밀번호. 비어 있으면 관리자 로그인은 항상 거부된다.
    admin_password: str = ""
    admin_token_expire_minutes: int = 60 * 12

    # 캐릭터 원장 저장 시 chat-svc 카탈로그 대조용. 비어 있으면 대조를 건너뛴다.
    chat_svc_base_url: str = ""
    chat_svc_internal_token: str = ""
    chat_svc_timeout_seconds: float = 3.0

    # 공장 넣기 서비스(app.factory_import_main). 토큰이 비어 있거나 32자 미만이면 모든 요청을 거절한다.
    factory_import_token: str = ""
    # content.segments 를 바꾼 뒤 api-svc 설정 캐시(30초)가 지나도록 기다리는 시간.
    factory_import_segments_wait_seconds: float = 35.0
    # 비우면 "로그인 없는 목록에 안 보이는지" 확인을 건너뛴다. 예: https://dev.dokilabs.com
    factory_import_public_api_base_url: str = ""
    # chat-svc 콘텐츠 쓰기 역할(chat_content). 접속 대상은 CHAT_DB_HOST/PORT/NAME 을 같이 쓴다 —
    # provisioning 의 chat-svc 미러가 factory-import profile 에 그 이름 그대로 넣는다.
    chat_db_content_user: str = ""
    chat_db_content_password: str = ""
    # voice-svc backoffice 면(공장 Voice 발행·확인). 주소는 배포가 ${infra.endpoints.voice} 로 준다.
    voice_service_url: str = ""
    voice_svc_backoffice_token: str = ""

    # S3 호환 오브젝트 스토리지 / CDN (미디어 저장)
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_s3_bucket: str = ""
    aws_s3_region: str = "ap-northeast-2"
    aws_s3_endpoint_url: str = ""
    cdn_base_url: str = ""

    @property
    def database_url(self) -> str:
        # f-string 조립은 비밀번호의 @·/ 같은 문자가 URL 구조를 깨뜨린다 —
        # api-svc와 같은 수정(URL.create 이스케이프)을 그대로 따른다.
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)

    @property
    def reporting_database_url(self) -> str:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.reporting_postgres_user or self.postgres_user,
            password=self.reporting_postgres_password or self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)

    @property
    def chat_reporting_database_url(self) -> str:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.chat_db_reader_user,
            password=self.chat_db_reader_password,
            host=self.chat_db_host,
            port=self.chat_db_port,
            database=self.chat_db_name,
        ).render_as_string(hide_password=False)

    @property
    def chat_content_database_url(self) -> str:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.chat_db_content_user,
            password=self.chat_db_content_password,
            host=self.chat_db_host,
            port=self.chat_db_port,
            database=self.chat_db_name,
        ).render_as_string(hide_password=False)

    @property
    def cors_origin_list(self) -> list[str]:
        if not self.cors_origins.strip():
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        if not self.allowed_hosts.strip():
            return []
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        if self.debug:
            return self

        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                "JWT_SECRET must be a unique value with at least 32 characters in production"
            )

        if not self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS must be set in production")

        if self.reporting_postgres_user and self.reporting_postgres_user == self.postgres_user:
            raise ValueError("REPORTING_POSTGRES_USER must be a separate read-only database role")
        if self.chat_db_reader_user in {"chat_runtime", "chat_admin", "chat_migrator", "chat_content"}:
            raise ValueError("CHAT_DB_READER_USER must be a separate read-only database role")

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

from pathlib import Path
from typing import Annotated, ClassVar

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

from src.shared.audit_request.constants import LOG_LEVEL


class Settings(BaseSettings):
    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_file=".env", extra="ignore"
    )
    recordings_dir: Path = Path("data/recordings")
    api_token: SecretStr
    cors_origins: Annotated[list[str], NoDecode] = []
    log_level: LOG_LEVEL = "INFO"

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    whisper_model: str = "large-v3"
    whisper_model_dir: Path = Path("data/models")
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_cpu_threads: int = 4
    progress_interval_seconds: float = 1.0

    recording_purge_days: int = 30

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @property
    def whisper_model_path(self) -> Path:
        return self.whisper_model_dir / self.whisper_model

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings: Settings = Settings()  # pyright: ignore[reportCallIssue]

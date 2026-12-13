import datetime
import uuid

from pydantic import JsonValue
from sqlalchemy import Column, DateTime, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

from src.recording.constants import DIRECTION, EXTENSION_FORMAT, STATUS
from src.shared.audit_change.model import AuditedTable


class Recording(AuditedTable, table=True):
    folder: str = Field(unique=True)
    date: datetime.datetime = Field(sa_type=DateTime(timezone=True), index=True)
    contact: str = Field(index=True)
    direction: DIRECTION = Field(sa_type=String)

    audio_format: EXTENSION_FORMAT = Field(sa_type=String)
    mixed_sha256: str = Field()
    uplink_sha256: str = Field()
    downlink_sha256: str = Field()
    duration_seconds: float | None = Field(default=None)
    version: int = Field(default=1)

    status: STATUS = Field(default="pending", sa_type=String, index=True)
    attempts: int = Field(default=0)
    error: str | None = Field(default=None, sa_type=Text)
    process_log: list[dict[str, JsonValue]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False)
    )
    processed_at: datetime.datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    progress: int | None = Field(default=None, sa_type=SmallInteger)
    estimated_finish_at: datetime.datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )

    transcription: str | None = Field(default=None, sa_type=Text)
    segments: list[dict[str, JsonValue]] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    language: str | None = Field(default=None)

    audit_request_id: uuid.UUID | None = Field(
        default=None, foreign_key="audit_request.id", ondelete="SET NULL"
    )

    deleted_at: datetime.datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True), index=True
    )

    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.UTC),
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.UTC),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": lambda: datetime.datetime.now(tz=datetime.UTC)},
    )

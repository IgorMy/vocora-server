import datetime
import uuid

from pydantic import JsonValue
from sqlalchemy import Column, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

from src.health.model.constants import MODEL_CHECK_KIND, MODEL_CHECK_STATUS
from src.shared.database.table import TableModel


class ModelCheck(TableModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid7, primary_key=True)
    kind: MODEL_CHECK_KIND = Field(sa_type=String, index=True)
    model: str = Field(index=True)
    status: MODEL_CHECK_STATUS = Field(sa_type=String)
    detail: dict[str, JsonValue] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    duration_ms: int | None = Field(default=None)
    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.UTC),
        sa_type=DateTime(timezone=True),
        index=True,
    )
    started_at: datetime.datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    finished_at: datetime.datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )

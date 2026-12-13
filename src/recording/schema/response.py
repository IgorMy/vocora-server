import datetime
import uuid
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from src.recording.constants import DIRECTION, STATUS
from src.recording.schema.segment import RecordingSegment


class RecordingSummary(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field()
    date: datetime.datetime = Field()
    contact: str = Field()
    direction: DIRECTION = Field()
    status: STATUS = Field()
    progress: int | None = Field()
    estimated_finish_at: datetime.datetime | None = Field()
    duration_seconds: float | None = Field()
    language: str | None = Field()
    version: int = Field()
    created_at: datetime.datetime = Field()
    updated_at: datetime.datetime = Field()
    deleted_at: datetime.datetime | None = Field()


class RecordingDetail(RecordingSummary):
    audio_format: str = Field()
    transcription: str | None = Field()
    segments: list[RecordingSegment] | None = Field()
    processed_at: datetime.datetime | None = Field()
    error: str | None = Field()


class RecordingPage(BaseModel):
    items: list[RecordingSummary] = Field()
    next_offset: int | None = Field()

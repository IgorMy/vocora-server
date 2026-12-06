import datetime
import uuid

from pydantic import BaseModel, Field

from src.health.worker.constants import WORKER_STATUS


class QueueJobs(BaseModel):
    """Jobs of one queue in one procrastinate status ("doing" or "todo")."""

    queue: str = Field()
    status: str = Field()
    count: int = Field()
    # recording_id argument of one of the jobs, to tell which recording is running
    recording_id: str | None = Field(default=None)


class WorkerSnapshot(BaseModel):
    """Raw data read from procrastinate's tables, all at the database's clock."""

    now: datetime.datetime = Field()
    heartbeats: list[datetime.datetime] = Field()
    jobs: list[QueueJobs] = Field()


class WorkerStatusResponse(BaseModel):
    status: WORKER_STATUS = Field()
    last_heartbeat: datetime.datetime | None = Field()
    # Only when status is "processing"
    recording_id: uuid.UUID | None = Field(default=None)
    pending: int = Field()

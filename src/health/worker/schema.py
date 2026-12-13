import datetime
import uuid

from pydantic import BaseModel, Field

from src.health.worker.constants import WORKER_STATUS


class QueueJobs(BaseModel):
    queue: str = Field()
    status: str = Field()
    count: int = Field()
    recording_id: str | None = Field(default=None)


class WorkerSnapshot(BaseModel):
    now: datetime.datetime = Field()
    heartbeats: list[datetime.datetime] = Field()
    jobs: list[QueueJobs] = Field()


class WorkerStatusResponse(BaseModel):
    status: WORKER_STATUS = Field()
    last_heartbeat: datetime.datetime | None = Field()
    recording_id: uuid.UUID | None = Field(default=None)
    pending: int = Field()

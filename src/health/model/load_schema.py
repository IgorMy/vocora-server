import datetime
import uuid
from typing import Literal

from pydantic import BaseModel, Field

LOAD_TEST_STATUS = Literal[
    "queued", "running", "ok", "error", "already_running", "worker_down", "never_run"
]


class LoadTestResponse(BaseModel):
    status: LOAD_TEST_STATUS = Field()
    check_id: uuid.UUID | None = Field(default=None)
    started_at: datetime.datetime | None = Field(default=None)
    finished_at: datetime.datetime | None = Field(default=None)
    duration_ms: int | None = Field(default=None)
    error: str | None = Field(default=None)

    def to_content(self) -> dict[str, object]:
        """Body as in the contract: each status carries only its own fields."""
        fields: dict[str, tuple[str, ...]] = {
            "queued": ("check_id", "started_at"),
            "running": ("check_id", "started_at"),
            "already_running": ("check_id",),
            "ok": ("check_id", "duration_ms", "finished_at"),
            "error": ("check_id", "error", "finished_at"),
            "worker_down": (),
            "never_run": (),
        }
        data = self.model_dump(mode="json")
        return {"status": self.status} | {k: data[k] for k in fields[self.status]}

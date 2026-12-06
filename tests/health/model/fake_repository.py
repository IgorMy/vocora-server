import uuid

from pydantic import JsonValue

from src.health.model.constants import MODEL_CHECK_KIND, MODEL_CHECK_STATUS
from src.health.model.model import ModelCheck


class FakeModelCheckRepository:
    """In-memory ModelCheckRepository: keeps the checks in a dict."""

    def __init__(self) -> None:
        self.checks: dict[uuid.UUID, ModelCheck] = {}

    async def create(self, check: ModelCheck) -> ModelCheck:
        self.checks[check.id] = check
        return check

    async def get(self, check_id: uuid.UUID) -> ModelCheck | None:
        return self.checks.get(check_id)

    async def latest(self, kind: MODEL_CHECK_KIND, model: str) -> ModelCheck | None:
        matches = [
            c for c in self.checks.values() if c.kind == kind and c.model == model
        ]
        return max(matches, key=lambda c: c.created_at, default=None)

    async def active(self, kind: MODEL_CHECK_KIND, model: str) -> ModelCheck | None:
        matches = [
            c
            for c in self.checks.values()
            if c.kind == kind and c.model == model and c.status in ("queued", "running")
        ]
        return max(matches, key=lambda c: c.created_at, default=None)

    async def start(self, check_id: uuid.UUID) -> None:
        self.checks[check_id].status = "running"

    async def finish(
        self,
        check_id: uuid.UUID,
        *,
        status: MODEL_CHECK_STATUS,
        duration_ms: int | None,
        detail: dict[str, JsonValue] | None = None,
    ) -> None:
        check = self.checks[check_id]
        check.status = status
        check.duration_ms = duration_ms
        check.detail = detail

    async def fail_active(
        self,
        reason: str,
        *,
        kind: MODEL_CHECK_KIND | None = None,
        check_id: uuid.UUID | None = None,
    ) -> int:
        closed = 0
        for check in self.checks.values():
            if (
                check.status in ("queued", "running")
                and (kind is None or check.kind == kind)
                and (check_id is None or check.id == check_id)
            ):
                check.status = "error"
                check.detail = {"error": reason}
                closed += 1
        return closed

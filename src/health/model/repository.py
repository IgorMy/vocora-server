import datetime
import uuid

from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from src.health.model.constants import MODEL_CHECK_KIND, MODEL_CHECK_STATUS
from src.health.model.model import ModelCheck

ACTIVE_STATUSES: tuple[MODEL_CHECK_STATUS, ...] = ("queued", "running")


class ModelCheckRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session: AsyncSession = session

    async def create(self, check: ModelCheck) -> ModelCheck:
        self.session.add(check)
        await self.session.commit()
        return check

    async def get(self, check_id: uuid.UUID) -> ModelCheck | None:
        return await self.session.get(ModelCheck, check_id)

    async def latest(self, kind: MODEL_CHECK_KIND, model: str) -> ModelCheck | None:
        result = await self.session.execute(
            select(ModelCheck)
            .where(col(ModelCheck.kind) == kind, col(ModelCheck.model) == model)
            .order_by(col(ModelCheck.created_at).desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def active(self, kind: MODEL_CHECK_KIND, model: str) -> ModelCheck | None:
        """The check of this kind still queued or running, if any."""
        result = await self.session.execute(
            select(ModelCheck)
            .where(
                col(ModelCheck.kind) == kind,
                col(ModelCheck.model) == model,
                col(ModelCheck.status).in_(ACTIVE_STATUSES),
            )
            .order_by(col(ModelCheck.created_at).desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def start(self, check_id: uuid.UUID) -> None:
        await self._set(
            check_id,
            status="running",
            started_at=datetime.datetime.now(tz=datetime.UTC),
        )

    async def finish(
        self,
        check_id: uuid.UUID,
        *,
        status: MODEL_CHECK_STATUS,
        duration_ms: int | None,
        detail: dict[str, JsonValue] | None = None,
    ) -> None:
        await self._set(
            check_id,
            status=status,
            duration_ms=duration_ms,
            detail=detail,
            finished_at=datetime.datetime.now(tz=datetime.UTC),
        )

    async def fail_active(
        self,
        reason: str,
        *,
        kind: MODEL_CHECK_KIND | None = None,
        check_id: uuid.UUID | None = None,
    ) -> int:
        """
        Closes with "error" the checks left queued/running (their worker died), so
        they never stay active forever. Returns how many were closed.
        """
        query = update(ModelCheck).where(col(ModelCheck.status).in_(ACTIVE_STATUSES))
        if kind is not None:
            query = query.where(col(ModelCheck.kind) == kind)
        if check_id is not None:
            query = query.where(col(ModelCheck.id) == check_id)
        result = await self.session.execute(
            query.values(
                status="error",
                detail={"error": reason},
                finished_at=datetime.datetime.now(tz=datetime.UTC),
            )
        )
        await self.session.commit()
        return result.rowcount  # pyright: ignore[reportAttributeAccessIssue]

    async def _set(self, check_id: uuid.UUID, **values: object) -> None:
        _ = await self.session.execute(
            update(ModelCheck).where(col(ModelCheck.id) == check_id).values(**values)
        )
        await self.session.commit()

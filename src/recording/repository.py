import datetime
import uuid

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from src.recording.constants import DELETED_FILTER
from src.recording.model import Recording
from src.recording.schema.update import RecordingUpdate
from src.shared.audit_change.constants import ACTOR
from src.shared.audit_change.repository import BaseRepository


class RecordingRepository(BaseRepository[Recording]):
    ignored_columns: frozenset[str] = frozenset(
        {"updated_at", "process_log", "segments", "progress", "estimated_finish_at"}
    )

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Recording)

    async def get(self, recording_id: uuid.UUID) -> Recording | None:
        return await self.session.get(Recording, recording_id)

    async def get_active(self, recording_id: uuid.UUID) -> Recording | None:
        recording = await self.get(recording_id)
        return recording if recording and recording.deleted_at is None else None

    async def find(
        self,
        *,
        updated_since: datetime.datetime | None,
        deleted: DELETED_FILTER,
        limit: int,
        offset: int,
    ) -> list[Recording]:
        query = select(Recording)
        if updated_since is not None:
            query = query.where(col(Recording.updated_at) > updated_since)
        if deleted == "exclude":
            query = query.where(col(Recording.deleted_at).is_(None))
        elif deleted == "only":
            query = query.where(col(Recording.deleted_at).is_not(None))
        result = await self.session.execute(
            query.order_by(col(Recording.updated_at), col(Recording.id))
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars())

    async def get_by_folder(self, folder: str) -> Recording | None:
        result = await self.session.execute(
            select(Recording).where(col(Recording.folder) == folder)
        )
        return result.scalar_one_or_none()

    async def lock_by_folder(self, folder: str) -> Recording | None:
        result = await self.session.execute(
            select(Recording)
            .where(col(Recording.folder) == folder)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def create(self, recording: Recording, *, actor: ACTOR) -> Recording:
        return await self._create(recording, actor=actor)

    async def update(
        self, recording_id: uuid.UUID, data: RecordingUpdate, *, actor: ACTOR
    ) -> None:
        await self._update(
            recording_id, data.model_dump(exclude_unset=True), actor=actor
        )

    async def set_progress(
        self,
        recording_id: uuid.UUID,
        version: int,
        progress: int,
        estimated_finish_at: datetime.datetime | None,
    ) -> None:
        try:
            _ = await self.session.execute(
                update(Recording)
                .where(
                    col(Recording.id) == recording_id,
                    col(Recording.version) == version,
                    col(Recording.status) == "transcribing",
                )
                .values(
                    progress=progress,
                    estimated_finish_at=estimated_finish_at,
                    updated_at=col(Recording.updated_at),
                )
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def soft_delete(self, recording_id: uuid.UUID, *, actor: ACTOR) -> None:
        await self._update(
            recording_id,
            {"deleted_at": datetime.datetime.now(tz=datetime.UTC)},
            actor=actor,
        )

    async def find_open_job_ids(self, recording_id: uuid.UUID) -> list[int]:
        result = await self.session.execute(
            text(
                """
                SELECT id FROM procrastinate_jobs
                WHERE task_name = 'process_recording'
                  AND status IN ('todo', 'doing')
                  AND args->>'recording_id' = :recording_id
                ORDER BY id
                """
            ),
            {"recording_id": str(recording_id)},
        )
        return [row[0] for row in result]

    async def find_purgeable_ids(self, cutoff: datetime.datetime) -> list[uuid.UUID]:
        result = await self.session.execute(
            select(col(Recording.id))
            .where(
                col(Recording.deleted_at).is_not(None),
                col(Recording.deleted_at) < cutoff,
            )
            .order_by(col(Recording.deleted_at), col(Recording.id))
        )
        return list(result.scalars())

    async def lock_purgeable(
        self, recording_id: uuid.UUID, cutoff: datetime.datetime
    ) -> Recording | None:
        recording = await self.session.get(
            Recording, recording_id, with_for_update=True, populate_existing=True
        )
        if (
            recording is None
            or recording.deleted_at is None
            or recording.deleted_at >= cutoff
        ):
            await self.session.rollback()
            return None
        return recording

    async def purge(self, recording: Recording, *, actor: ACTOR) -> None:
        await self._delete(recording, actor=actor)

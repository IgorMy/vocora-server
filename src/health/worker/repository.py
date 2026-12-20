import asyncio
import datetime
from typing import cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.health.worker.constants import QUERY_TIMEOUT_SECONDS
from src.health.worker.schema import QueueJobs, WorkerSnapshot

_HEARTBEATS = text("SELECT now() AS now, last_heartbeat FROM procrastinate_workers")
_NOW = text("SELECT now()")
_JOBS = text(
    """
    SELECT queue_name, status::text AS status, count(*) AS count,
           min(args->>'recording_id') AS recording_id
    FROM procrastinate_jobs
    WHERE status IN ('doing', 'todo')
    GROUP BY queue_name, status
    """
)


async def read_worker_snapshot(session: AsyncSession) -> WorkerSnapshot:
    async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
        now = cast(datetime.datetime, (await session.execute(_NOW)).scalar_one())
        heartbeats = (await session.execute(_HEARTBEATS)).all()
        jobs = (await session.execute(_JOBS)).all()
    return WorkerSnapshot(
        now=now,
        heartbeats=[cast(datetime.datetime, row.last_heartbeat) for row in heartbeats],
        jobs=[
            QueueJobs(
                queue=cast(str, row.queue_name),
                status=cast(str, row.status),
                count=row.count,  # pyright: ignore[reportArgumentType]
                recording_id=cast(str | None, row.recording_id),
            )
            for row in jobs
        ],
    )

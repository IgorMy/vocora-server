import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.health.worker.constants import QUERY_TIMEOUT_SECONDS
from src.health.worker.schema import QueueJobs, WorkerSnapshot

# Read only: procrastinate owns these tables, Vocora never writes in them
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
    """Heartbeats and pending/running jobs. Raises TimeoutError if Postgres is slow."""
    async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
        now = (await session.execute(_NOW)).scalar_one()
        heartbeats = (await session.execute(_HEARTBEATS)).all()
        jobs = (await session.execute(_JOBS)).all()
    return WorkerSnapshot(
        now=now,
        heartbeats=[row.last_heartbeat for row in heartbeats],
        jobs=[
            QueueJobs(
                queue=row.queue_name,
                status=row.status,
                count=row.count,
                recording_id=row.recording_id,
            )
            for row in jobs
        ],
    )

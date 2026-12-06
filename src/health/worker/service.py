import datetime
import logging
import uuid

from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from src.health.worker.constants import HEARTBEAT_TIMEOUT_SECONDS, RECORDING_QUEUE
from src.health.worker.repository import read_worker_snapshot
from src.health.worker.schema import WorkerSnapshot, WorkerStatusResponse
from src.shared.database.engine import SessionDep

logger = logging.getLogger(__name__)


def worker_status(snapshot: WorkerSnapshot) -> WorkerStatusResponse:
    """
    Decides the worker status from procrastinate's data (RN-11.1, RN-11.2, RN-11.3).
    Alive = the most recent heartbeat is at most HEARTBEAT_TIMEOUT_SECONDS old.
    Only jobs of the recording queue count as transcriptions.
    """
    last_heartbeat = max(snapshot.heartbeats, default=None)
    recording_jobs = [job for job in snapshot.jobs if job.queue == RECORDING_QUEUE]
    pending = sum(job.count for job in recording_jobs if job.status == "todo")

    alive = last_heartbeat is not None and snapshot.now - last_heartbeat <= (
        datetime.timedelta(seconds=HEARTBEAT_TIMEOUT_SECONDS)
    )
    if not alive:
        # A "doing" job left by a dead worker is not a running transcription
        return WorkerStatusResponse(
            status="down", last_heartbeat=last_heartbeat, pending=pending
        )

    running = next((job for job in recording_jobs if job.status == "doing"), None)
    if running is None:
        return WorkerStatusResponse(
            status="idle", last_heartbeat=last_heartbeat, pending=pending
        )
    return WorkerStatusResponse(
        status="processing",
        last_heartbeat=last_heartbeat,
        recording_id=uuid.UUID(running.recording_id) if running.recording_id else None,
        pending=pending,
    )


async def worker_status_service(session: SessionDep) -> WorkerStatusResponse:
    """Used as a dependency of the router, so tests can replace it."""
    try:
        snapshot = await read_worker_snapshot(session)
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        logger.warning("Could not read the worker status: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return worker_status(snapshot)

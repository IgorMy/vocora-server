import datetime
import uuid

import pytest
from fastapi import HTTPException

from src.health.worker.schema import QueueJobs, WorkerSnapshot
from src.health.worker.service import worker_status, worker_status_service

NOW = datetime.datetime(2026, 12, 6, 18, 0, 0, tzinfo=datetime.UTC)
RECORDING_ID = "0193a2b4-0000-7000-8000-000000000001"


def ago(seconds: float) -> datetime.datetime:
    return NOW - datetime.timedelta(seconds=seconds)


def snapshot(
    heartbeats: list[datetime.datetime], jobs: list[QueueJobs] | None = None
) -> WorkerSnapshot:
    return WorkerSnapshot(now=NOW, heartbeats=heartbeats, jobs=jobs or [])


def test_worker_status_no_workers() -> None:
    """UT-11.01 · RN-11.1: without any heartbeat the worker is down."""
    result = worker_status(snapshot([]))

    assert result.status == "down"
    assert result.last_heartbeat is None


def test_worker_status_heartbeat_expired() -> None:
    """UT-11.02 · RN-11.1: a heartbeat 61 s old means down."""
    assert worker_status(snapshot([ago(61)])).status == "down"


def test_worker_status_heartbeat_at_limit() -> None:
    """UT-11.03 · RN-11.1: a heartbeat exactly 60 s old still counts as alive."""
    assert worker_status(snapshot([ago(60)])).status == "idle"


def test_worker_status_several_workers_one_alive() -> None:
    """UT-11.04 · RN-11.1: one live worker is enough; the newest heartbeat is reported."""
    result = worker_status(snapshot([ago(300), ago(5)]))

    assert result.status == "idle"
    assert result.last_heartbeat == ago(5)


def test_worker_status_alive_without_jobs() -> None:
    """UT-11.05 · RN-11.2: alive and nothing running means idle."""
    assert worker_status(snapshot([ago(5)])).status == "idle"


def test_worker_status_processing() -> None:
    """UT-11.06 · RN-11.2: a "doing" job in the recording queue means processing."""
    jobs = [
        QueueJobs(queue="recording", status="doing", count=1, recording_id=RECORDING_ID)
    ]

    result = worker_status(snapshot([ago(5)], jobs))

    assert result.status == "processing"
    assert result.recording_id == uuid.UUID(RECORDING_ID)


def test_worker_status_ignores_other_queues() -> None:
    """UT-11.07 · RN-11.2: jobs of other queues are not transcriptions."""
    jobs = [
        QueueJobs(queue="model", status="doing", count=1),
        QueueJobs(queue="model", status="todo", count=2),
    ]

    result = worker_status(snapshot([ago(5)], jobs))

    assert result.status == "idle"
    assert result.pending == 0


def test_worker_status_pending() -> None:
    """UT-11.08 · RN-11.3: pending counts the "todo" jobs of the recording queue."""
    jobs = [QueueJobs(queue="recording", status="todo", count=3)]

    assert worker_status(snapshot([ago(5)], jobs)).pending == 3


def test_worker_status_down_with_pending() -> None:
    """UT-11.09 · RN-11.1, RN-11.3: down still reports the pending jobs."""
    jobs = [
        QueueJobs(queue="recording", status="todo", count=2),
        # Left "doing" by the dead worker: must not turn the status into processing
        QueueJobs(
            queue="recording", status="doing", count=1, recording_id=RECORDING_ID
        ),
    ]

    result = worker_status(snapshot([], jobs))

    assert result.status == "down"
    assert result.pending == 2
    assert result.recording_id is None


async def test_worker_status_service_database_unavailable() -> None:
    """F-11 caso límite: if Postgres does not answer, 503 instead of hanging."""

    class BrokenSession:
        async def execute(self, *_: object) -> None:
            raise OSError("connection refused")

    with pytest.raises(HTTPException) as error:
        await worker_status_service(BrokenSession())  # pyright: ignore[reportArgumentType]

    assert error.value.status_code == 503

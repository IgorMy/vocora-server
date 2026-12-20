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
    result = worker_status(snapshot([]))

    assert result.status == "down"
    assert result.last_heartbeat is None


def test_worker_status_heartbeat_expired() -> None:
    assert worker_status(snapshot([ago(61)])).status == "down"


def test_worker_status_heartbeat_at_limit() -> None:
    assert worker_status(snapshot([ago(60)])).status == "idle"


def test_worker_status_several_workers_one_alive() -> None:
    result = worker_status(snapshot([ago(300), ago(5)]))

    assert result.status == "idle"
    assert result.last_heartbeat == ago(5)


def test_worker_status_alive_without_jobs() -> None:
    assert worker_status(snapshot([ago(5)])).status == "idle"


def test_worker_status_processing() -> None:
    jobs = [
        QueueJobs(queue="recording", status="doing", count=1, recording_id=RECORDING_ID)
    ]

    result = worker_status(snapshot([ago(5)], jobs))

    assert result.status == "processing"
    assert result.recording_id == uuid.UUID(RECORDING_ID)


def test_worker_status_ignores_other_queues() -> None:
    jobs = [
        QueueJobs(queue="model", status="doing", count=1),
        QueueJobs(queue="model", status="todo", count=2),
    ]

    result = worker_status(snapshot([ago(5)], jobs))

    assert result.status == "idle"
    assert result.pending == 0


def test_worker_status_pending() -> None:
    jobs = [QueueJobs(queue="recording", status="todo", count=3)]

    assert worker_status(snapshot([ago(5)], jobs)).pending == 3


def test_worker_status_down_with_pending() -> None:
    jobs = [
        QueueJobs(queue="recording", status="todo", count=2),
        QueueJobs(
            queue="recording", status="doing", count=1, recording_id=RECORDING_ID
        ),
    ]

    result = worker_status(snapshot([], jobs))

    assert result.status == "down"
    assert result.pending == 2
    assert result.recording_id is None


async def test_worker_status_service_database_unavailable() -> None:

    class BrokenSession:
        async def execute(self, *_: object) -> None:
            raise OSError("connection refused")

    with pytest.raises(HTTPException) as error:
        _ = await worker_status_service(BrokenSession())  # pyright: ignore[reportArgumentType]

    assert error.value.status_code == 503

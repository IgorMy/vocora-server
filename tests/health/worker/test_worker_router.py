import datetime
import uuid

import pytest
from httpx import AsyncClient

from src.health.worker.schema import WorkerStatusResponse
from src.health.worker.service import worker_status_service
from src.main import app

HEARTBEAT = datetime.datetime(2026, 12, 6, 18, 0, 5, tzinfo=datetime.UTC)
RECORDING_ID = uuid.UUID("0193a2b4-0000-7000-8000-000000000001")


def override(result: WorkerStatusResponse) -> None:
    async def fake() -> WorkerStatusResponse:
        return result

    app.dependency_overrides[worker_status_service] = fake


async def test_worker_router_idle(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-11.10 · RN-11.2: idle answers 200 with the contract body."""
    override(WorkerStatusResponse(status="idle", last_heartbeat=HEARTBEAT, pending=0))

    response = await client.get("/health/worker", headers=auth_headers)

    assert response.status_code == 200
    assert response.json() == {
        "status": "idle",
        "last_heartbeat": "2026-12-06T18:00:05Z",
        "pending": 0,
    }


async def test_worker_router_processing(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-11.10 · RN-11.2: processing answers 200 with the recording id."""
    override(
        WorkerStatusResponse(
            status="processing",
            last_heartbeat=HEARTBEAT,
            recording_id=RECORDING_ID,
            pending=3,
        )
    )

    response = await client.get("/health/worker", headers=auth_headers)

    assert response.status_code == 200
    assert response.json() == {
        "status": "processing",
        "last_heartbeat": "2026-12-06T18:00:05Z",
        "recording_id": str(RECORDING_ID),
        "pending": 3,
    }


async def test_worker_router_down(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-11.11 · RN-11.1: down answers 503 with the contract body."""
    override(WorkerStatusResponse(status="down", last_heartbeat=None, pending=2))

    response = await client.get("/health/worker", headers=auth_headers)

    assert response.status_code == 503
    assert response.json() == {"status": "down", "last_heartbeat": None, "pending": 2}


async def test_worker_router_only_contract_fields(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-11.12: the body has only the contract fields (no paths, no contacts)."""
    override(
        WorkerStatusResponse(
            status="processing",
            last_heartbeat=HEARTBEAT,
            recording_id=RECORDING_ID,
            pending=0,
        )
    )

    response = await client.get("/health/worker", headers=auth_headers)

    assert set(response.json()) <= {
        "status",
        "last_heartbeat",
        "recording_id",
        "pending",
    }


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
async def test_worker_router_requires_token(
    client: AsyncClient, headers: dict[str, str]
) -> None:
    """UT-11.13: without a valid token the endpoint answers 401."""
    override(WorkerStatusResponse(status="idle", last_heartbeat=HEARTBEAT, pending=0))

    response = await client.get("/health/worker", headers=headers)

    assert response.status_code == 401

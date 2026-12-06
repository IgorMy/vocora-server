import datetime
import uuid

import pytest
from httpx import AsyncClient

from src.health.model.load_schema import LoadTestResponse
from src.health.model.load_service import (
    get_load_test_service,
    request_load_test_service,
)
from src.main import app

CHECK_ID = uuid.UUID("0193a2b4-0000-7000-8000-0000000000aa")
FINISHED = datetime.datetime(2026, 12, 6, 19, 0, 41, tzinfo=datetime.UTC)


class Calls:
    count: int = 0


def override_post(result: LoadTestResponse, calls: Calls | None = None) -> None:
    async def fake() -> LoadTestResponse:
        if calls is not None:
            calls.count += 1
        return result

    app.dependency_overrides[request_load_test_service] = fake


def override_get(result: LoadTestResponse) -> None:
    async def fake() -> LoadTestResponse:
        return result

    app.dependency_overrides[get_load_test_service] = fake


@pytest.mark.parametrize(
    ("result", "code", "body"),
    [
        (
            LoadTestResponse(status="queued", check_id=CHECK_ID),
            202,
            {"status": "queued", "check_id": str(CHECK_ID), "started_at": None},
        ),
        (
            LoadTestResponse(status="already_running", check_id=CHECK_ID),
            409,
            {"status": "already_running", "check_id": str(CHECK_ID)},
        ),
        (LoadTestResponse(status="worker_down"), 503, {"status": "worker_down"}),
    ],
)
async def test_post_load_test(
    client: AsyncClient,
    auth_headers: dict[str, str],
    result: LoadTestResponse,
    code: int,
    body: dict[str, object],
) -> None:
    """UT-13.11: queued / already running / worker down -> 202 / 409 / 503."""
    override_post(result)

    response = await client.post("/health/model/load", headers=auth_headers)

    assert response.status_code == code
    assert response.json() == body


async def test_post_load_test_rate_limit(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-13.12: a second POST within a minute -> 429."""
    calls = Calls()
    override_post(LoadTestResponse(status="queued", check_id=CHECK_ID), calls)

    first = await client.post("/health/model/load", headers=auth_headers)
    second = await client.post("/health/model/load", headers=auth_headers)

    assert first.status_code == 202
    assert second.status_code == 429


@pytest.mark.parametrize(
    ("result", "code", "body"),
    [
        (LoadTestResponse(status="never_run"), 404, {"status": "never_run"}),
        (
            LoadTestResponse(status="running", check_id=CHECK_ID, started_at=FINISHED),
            200,
            {
                "status": "running",
                "check_id": str(CHECK_ID),
                "started_at": "2026-12-06T19:00:41Z",
            },
        ),
        (
            LoadTestResponse(
                status="ok", check_id=CHECK_ID, duration_ms=41230, finished_at=FINISHED
            ),
            200,
            {
                "status": "ok",
                "check_id": str(CHECK_ID),
                "duration_ms": 41230,
                "finished_at": "2026-12-06T19:00:41Z",
            },
        ),
        (
            LoadTestResponse(
                status="error",
                check_id=CHECK_ID,
                error="MemoryError",
                finished_at=FINISHED,
            ),
            503,
            {
                "status": "error",
                "check_id": str(CHECK_ID),
                "error": "MemoryError",
                "finished_at": "2026-12-06T19:00:41Z",
            },
        ),
    ],
)
async def test_get_load_test(
    client: AsyncClient,
    auth_headers: dict[str, str],
    result: LoadTestResponse,
    code: int,
    body: dict[str, object],
) -> None:
    """UT-13.13: never_run / queued·running·ok / error -> 404 / 200 / 503."""
    override_get(result)

    response = await client.get("/health/model/load", headers=auth_headers)

    assert response.status_code == code
    assert response.json() == body


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
async def test_load_test_requires_token(
    client: AsyncClient, headers: dict[str, str]
) -> None:
    """UT-13.14: POST and GET without a valid token -> 401, nothing is queued."""
    calls = Calls()
    override_post(LoadTestResponse(status="queued", check_id=CHECK_ID), calls)
    override_get(LoadTestResponse(status="never_run"))

    post = await client.post("/health/model/load", headers=headers)
    get = await client.get("/health/model/load", headers=headers)

    assert post.status_code == 401
    assert get.status_code == 401
    assert calls.count == 0

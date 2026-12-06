import datetime

import pytest
from httpx import AsyncClient

from src.health.model.schema import IntegrityInfo, ModelStatusResponse
from src.health.model.service import model_status_service
from src.main import app

CHECKED = datetime.datetime(2026, 12, 6, 4, 0, 30, tzinfo=datetime.UTC)


def override(result: ModelStatusResponse) -> None:
    async def fake() -> ModelStatusResponse:
        return result

    app.dependency_overrides[model_status_service] = fake


async def test_model_router_ok(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-12.15: ok answers 200 with the contract body."""
    override(
        ModelStatusResponse(
            status="ok",
            model="large-v3",
            integrity=IntegrityInfo(status="ok", checked_at=CHECKED),
        )
    )

    response = await client.get("/health/model", headers=auth_headers)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "model": "large-v3",
        "integrity": {"status": "ok", "checked_at": "2026-12-06T04:00:30Z"},
    }


async def test_model_router_present(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """UT-12.15: present answers 200 with the integrity still pending."""
    override(
        ModelStatusResponse(
            status="present",
            model="large-v3",
            integrity=IntegrityInfo(status="pending", checked_at=None),
        )
    )

    response = await client.get("/health/model", headers=auth_headers)

    assert response.status_code == 200
    assert response.json() == {
        "status": "present",
        "model": "large-v3",
        "integrity": {"status": "pending", "checked_at": None},
    }


@pytest.mark.parametrize(
    ("result", "body"),
    [
        (
            ModelStatusResponse(status="missing", model="large-v3", missing_files=None),
            {"status": "missing", "model": "large-v3", "missing_files": None},
        ),
        (
            ModelStatusResponse(
                status="missing", model="large-v3", missing_files=["model.bin"]
            ),
            {"status": "missing", "model": "large-v3", "missing_files": ["model.bin"]},
        ),
        (
            ModelStatusResponse(status="no_manifest", model="large-v3"),
            {"status": "no_manifest", "model": "large-v3"},
        ),
        (
            ModelStatusResponse(
                status="corrupted",
                model="large-v3",
                integrity=IntegrityInfo(
                    status="corrupted", checked_at=CHECKED, files=["model.bin"]
                ),
            ),
            {
                "status": "corrupted",
                "model": "large-v3",
                "integrity": {
                    "status": "corrupted",
                    "checked_at": "2026-12-06T04:00:30Z",
                    "files": ["model.bin"],
                },
            },
        ),
    ],
)
async def test_model_router_unavailable(
    client: AsyncClient,
    auth_headers: dict[str, str],
    result: ModelStatusResponse,
    body: dict[str, object],
) -> None:
    """UT-12.16: missing / no_manifest / corrupted answer 503 with the contract body."""
    override(result)

    response = await client.get("/health/model", headers=auth_headers)

    assert response.status_code == 503
    assert response.json() == body


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
async def test_model_router_requires_token(
    client: AsyncClient, headers: dict[str, str]
) -> None:
    """UT-12.17: without a valid token the endpoint answers 401."""
    override(ModelStatusResponse(status="no_manifest", model="large-v3"))

    response = await client.get("/health/model", headers=headers)

    assert response.status_code == 401

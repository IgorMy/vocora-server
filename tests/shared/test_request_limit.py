from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from src.main import app as main_app
from src.shared.request_limit import (
    MAX_REQUEST_SIZE,
    REQUEST_TOO_LARGE_DETAIL,
    RequestSizeLimitMiddleware,
)

LIMIT = 100


async def read_body(request: Request) -> Response:
    body = await request.body()
    return JSONResponse({"size": len(body)})


@pytest.fixture
async def limited() -> AsyncIterator[AsyncClient]:
    app = Starlette(routes=[Route("/", read_body, methods=["POST"])])
    app.add_middleware(RequestSizeLimitMiddleware, max_size=LIMIT)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def chunks(total: int, size: int = 10) -> AsyncIterator[bytes]:
    for _ in range(total // size):
        yield b"x" * size


def test_limit_is_three_audios_plus_one_megabyte() -> None:
    assert MAX_REQUEST_SIZE == 301 * 1024 * 1024


async def test_body_within_limit_passes(limited: AsyncClient) -> None:
    response = await limited.post("/", content=b"x" * LIMIT)
    assert response.status_code == 200
    assert response.json() == {"size": LIMIT}


async def test_content_length_over_limit_returns_413(limited: AsyncClient) -> None:
    response = await limited.post("/", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413
    assert response.json() == {"detail": REQUEST_TOO_LARGE_DETAIL}


async def test_content_length_over_limit_does_not_reach_the_app() -> None:
    called = False

    async def inner(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal called
        called = True

    app = RequestSizeLimitMiddleware(inner, max_size=LIMIT)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413
    assert not called


async def test_streamed_body_over_limit_returns_413(limited: AsyncClient) -> None:
    response = await limited.post("/", content=chunks(LIMIT + 10))
    assert response.status_code == 413
    assert response.json() == {"detail": REQUEST_TOO_LARGE_DETAIL}


async def test_streamed_body_within_limit_passes(limited: AsyncClient) -> None:
    response = await limited.post("/", content=chunks(LIMIT))
    assert response.status_code == 200


async def test_main_app_has_the_limit_middleware() -> None:
    assert any(m.cls is RequestSizeLimitMiddleware for m in main_app.user_middleware)

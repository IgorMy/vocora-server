from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from httpx import AsyncClient
from starlette.types import Message, Receive, Scope, Send

from src.shared.config import Settings
from src.shared.request_limit import (
    MAX_REQUEST_SIZE,
    REQUEST_TOO_LARGE_DETAIL,
    RequestSizeLimitMiddleware,
)
from tests.recording.doubles import Doubles
from tests.recording.test_acceptance_core import DATA, FOLDER, audios

MB = 1024 * 1024

# Escenario: Petición demasiado grande
BOUNDARY = "xyz"
MULTIPART = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


async def endless_body(total: int) -> AsyncIterator[bytes]:
    yield (
        f"--{BOUNDARY}\r\n"
        'Content-Disposition: form-data; name="mixed"; filename="mixed.m4a"\r\n'
        "Content-Type: audio/mp4\r\n\r\n"
    ).encode()
    block = b"a" * MB
    sent = 0
    while sent < total:
        yield block
        sent += len(block)


def assert_nothing_stored(doubles: Doubles, root: Path) -> None:
    assert doubles.repository.created == []
    assert doubles.job.deferred == []
    assert list(root.iterdir()) == []


@pytest.fixture
def root(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


def test_limit_is_301_mb() -> None:
    assert MAX_REQUEST_SIZE == 301 * MB


async def test_413_with_content_length_without_reading_body(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    response = await client.post(
        "/v0/recording",
        headers={
            **auth_headers,
            **MULTIPART,
            "Content-Length": str(MAX_REQUEST_SIZE + 1),
        },
        content=b"tiny",
    )
    assert response.status_code == 413
    assert response.json() == {"detail": REQUEST_TOO_LARGE_DETAIL}
    assert "Traceback" not in response.text
    assert_nothing_stored(doubles, root)


async def test_413_streaming_without_content_length(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    response = await client.post(
        "/v0/recording",
        headers={**auth_headers, **MULTIPART},
        content=endless_body(MAX_REQUEST_SIZE + MB),
    )
    assert response.status_code == 413
    assert response.json() == {"detail": REQUEST_TOO_LARGE_DETAIL}
    assert_nothing_stored(doubles, root)
    assert all(e.event != "Recording received" for e in doubles.audit.entries)


async def test_normal_upload_without_content_length_is_201(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    built = httpx.Request("POST", "http://test/v0/recording", files=audios(), data=DATA)
    body = built.read()

    async def streamed() -> AsyncIterator[bytes]:
        yield body[:50]
        yield body[50:]

    response = await client.post(
        "/v0/recording",
        headers={
            **auth_headers,
            "Content-Type": built.headers["Content-Type"],
        },
        content=streamed(),
    )
    assert response.status_code == 201
    assert len(doubles.repository.created) == 1
    assert len(doubles.job.deferred) == 1
    assert (root / FOLDER / "mixed.m4a").read_bytes() == b"audio-mixed"


async def test_app_exception_without_rejection_propagates() -> None:
    async def failing_app(_scope: Scope, receive: Receive, _send: Send) -> None:
        _ = await receive()
        raise RuntimeError("boom")

    middleware = RequestSizeLimitMiddleware(failing_app, max_size=100)

    async def receive() -> Message:
        return {"type": "http.request", "body": b"ok", "more_body": False}

    async def send(_message: Message) -> None:
        return None

    scope: Scope = {"type": "http", "method": "POST", "path": "/", "headers": []}
    with pytest.raises(RuntimeError, match="boom"):
        await middleware(scope, receive, send)


async def test_300_mb_declared_is_not_413(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    response = await client.post(
        "/v0/recording",
        headers={**auth_headers, **MULTIPART, "Content-Length": str(300 * MB)},
        content=b"tiny",
    )
    assert response.status_code != 413
    assert_nothing_stored(doubles, root)

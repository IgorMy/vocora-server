from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.shared.config import Settings
from src.shared.request_limit import MAX_REQUEST_SIZE, REQUEST_TOO_LARGE_DETAIL
from tests.recording.doubles import Doubles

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

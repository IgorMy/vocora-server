import asyncio
import hashlib
from pathlib import Path

import pytest
from httpx import AsyncClient, Response
from starlette.datastructures import UploadFile

from src.recording.services import upload_recording
from src.shared.config import Settings
from tests.recording.doubles import Doubles
from tests.recording.test_acceptance_core import FOLDER, NAMES, audios, upload

pytestmark = pytest.mark.usefixtures("doubles", "root")


@pytest.fixture
def root(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


async def test_audios_are_read_in_bounded_chunks(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_recording, "CHUNK_SIZE", 4)
    sizes: list[int] = []
    original = UploadFile.read

    async def spy(self: UploadFile, size: int = -1) -> bytes:
        sizes.append(size)
        return await original(self, size)

    monkeypatch.setattr(UploadFile, "read", spy)

    response = await upload(client, auth_headers)

    assert response.status_code == 201
    assert sizes
    assert set(sizes) == {4}
    for name in NAMES:
        assert (root / FOLDER / f"{name}.m4a").read_bytes() == f"audio-{name}".encode()


async def test_stored_hash_matches_sha256_of_full_content(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_recording, "CHUNK_SIZE", 3)
    _ = await upload(client, auth_headers)
    recording = doubles.repository.created[0]
    assert recording.mixed_sha256 == hashlib.sha256(b"audio-mixed").hexdigest()
    assert recording.uplink_sha256 == hashlib.sha256(b"audio-uplink").hexdigest()
    assert recording.downlink_sha256 == hashlib.sha256(b"audio-downlink").hexdigest()


async def test_received_event_keeps_sizes(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers)
    entry = next(e for e in doubles.audit.entries if e.event == "Recording received")
    assert entry.extra is not None
    assert entry.extra["sizes"] == {name: len(f"audio-{name}") for name in NAMES}


async def test_repeated_upload_compares_hash_against_disk(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_recording, "CHUNK_SIZE", 4)
    _ = await upload(client, auth_headers)
    response = await upload(client, auth_headers)
    assert response.status_code == 200
    assert len(doubles.repository.created) == 1
    assert len(doubles.job.deferred) == 1
    assert list((root / FOLDER).glob("*.part")) == []


async def test_missing_file_on_disk_is_not_a_repeat(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers)
    (root / FOLDER / "uplink.m4a").unlink()
    response = await upload(client, auth_headers)
    assert response.status_code == 201
    assert (root / FOLDER / "uplink.m4a").exists()
    assert doubles.repository.updates


async def test_different_audio_overwrites_without_leftovers(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
) -> None:
    _ = await upload(client, auth_headers)
    response = await upload(client, auth_headers, audios(b"-v2"))
    assert response.status_code == 201
    assert (root / FOLDER / "mixed.m4a").read_bytes() == b"audio-mixed-v2"
    assert sorted(p.name for p in (root / FOLDER).iterdir()) == [
        "downlink.m4a",
        "mixed.m4a",
        "uplink.m4a",
    ]


async def test_failed_write_leaves_no_partial_audio(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = await upload(client, auth_headers)
    original = (root / FOLDER / "mixed.m4a").read_bytes()
    calls = 0
    real_read = UploadFile.read

    async def failing(self: UploadFile, size: int = -1) -> bytes:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError("disk failure")
        return await real_read(self, size)

    monkeypatch.setattr(UploadFile, "read", failing)
    with pytest.raises(OSError):
        _ = await upload(client, auth_headers, audios(b"-v2"))
    assert (root / FOLDER / "mixed.m4a").read_bytes() == original
    assert sorted(p.name for p in (root / FOLDER).iterdir()) == [
        "downlink.m4a",
        "mixed.m4a",
        "uplink.m4a",
    ]


async def test_failed_first_upload_leaves_no_folder(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing(_self: UploadFile, _size: int = -1) -> bytes:
        raise OSError("disk failure")

    monkeypatch.setattr(UploadFile, "read", failing)
    with pytest.raises(OSError):
        _ = await upload(client, auth_headers)
    assert list(root.iterdir()) == []


async def test_concurrent_uploads_of_same_call_never_mix_bytes(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_recording, "CHUNK_SIZE", 4)
    real_read = UploadFile.read

    async def yielding(self: UploadFile, size: int = -1) -> bytes:
        await asyncio.sleep(0)
        return await real_read(self, size)

    monkeypatch.setattr(UploadFile, "read", yielding)
    variants = (b"-AAAAAAAAAAAA", b"-BBBBBBBBBBBB")

    async def send(suffix: bytes) -> Response:
        return await upload(client, auth_headers, audios(suffix))

    responses = await asyncio.gather(*(send(suffix) for suffix in variants))

    assert all(r.status_code in (200, 201) for r in responses)
    folder = root / FOLDER
    assert sorted(p.name for p in folder.iterdir()) == [
        "downlink.m4a",
        "mixed.m4a",
        "uplink.m4a",
    ]
    for name in NAMES:
        expected = [f"audio-{name}".encode() + suffix for suffix in variants]
        assert (folder / f"{name}.m4a").read_bytes() in expected

    stored = doubles.repository.created[0]
    final = {
        "mixed": stored.mixed_sha256,
        "uplink": stored.uplink_sha256,
        "downlink": stored.downlink_sha256,
    }
    if doubles.repository.updates:
        fields = doubles.repository.updates[-1][1]
        final = {name: str(fields[f"{name}_sha256"]) for name in NAMES}
    for name in NAMES:
        content = (folder / f"{name}.m4a").read_bytes()
        assert final[name] == hashlib.sha256(content).hexdigest()

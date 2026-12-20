import hashlib
from pathlib import Path

import pytest
from httpx import AsyncClient
from starlette.datastructures import UploadFile

from src.recording import constants
from src.shared.config import Settings
from tests.recording.doubles import Doubles
from tests.recording.test_acceptance_core import FOLDER, NAMES, audios, upload

pytestmark = pytest.mark.usefixtures("doubles", "root")

BIG = b"0123456789" * (constants.CHUNK_SIZE // 10 * 2 + 7)


@pytest.fixture
def root(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


def big_audios(suffix: bytes = b"") -> dict[str, tuple[str, bytes, str]]:
    return {n: (f"{n}.m4a", BIG + n.encode() + suffix, "audio/mp4") for n in NAMES}


# Escenario: La subida no carga los audios enteros en memoria
async def test_chunk_size_is_1_mib() -> None:
    assert constants.CHUNK_SIZE == 1024 * 1024


async def test_audios_read_in_blocks_and_hash_matches(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sizes: list[int] = []
    original = UploadFile.read

    async def spy(self: UploadFile, size: int = -1) -> bytes:
        sizes.append(size)
        return await original(self, size)

    monkeypatch.setattr(UploadFile, "read", spy)
    files = big_audios()
    response = await upload(client, auth_headers, files)

    assert response.status_code == 201
    assert -1 not in sizes
    assert set(sizes) == {constants.CHUNK_SIZE}
    assert len(sizes) >= 3 * 3  # más de un bloque por audio, más el vacío final
    [recording] = doubles.repository.created
    for name in NAMES:
        content = files[name][1]
        assert (root / FOLDER / f"{name}.m4a").read_bytes() == content
        assert (
            getattr(recording, f"{name}_sha256") == hashlib.sha256(content).hexdigest()
        )


async def test_received_event_sizes_unchanged_and_no_contact(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    files = big_audios()
    _ = await upload(client, auth_headers, files)
    entry = next(e for e in doubles.audit.entries if e.event == "Recording received")
    assert entry.extra is not None
    assert entry.extra["sizes"] == {n: len(files[n][1]) for n in NAMES}
    dump = repr([(e.event, e.extra) for e in doubles.audit.entries])
    assert "Juan" not in dump


# Escenario: Subida repetida comparando por hash
async def test_repeat_same_audios_200_without_record(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    files = big_audios()
    first = await upload(client, auth_headers, files)
    second = await upload(client, auth_headers, files)
    assert (first.status_code, second.status_code) == (201, 200)
    assert len(doubles.repository.created) == 1
    assert doubles.repository.updates == []
    assert len(doubles.job.deferred) == 1
    assert sorted(p.name for p in (root / FOLDER).iterdir()) == sorted(
        f"{n}.m4a" for n in NAMES
    )


async def test_repeat_with_one_different_audio_overwrites_and_bumps_version(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers, big_audios())
    changed = big_audios()
    changed["uplink"] = ("uplink.m4a", BIG + b"changed", "audio/mp4")
    response = await upload(client, auth_headers, changed)
    assert response.status_code == 201
    [recording] = doubles.repository.created
    assert recording.version == 2
    assert (root / FOLDER / "uplink.m4a").read_bytes() == BIG + b"changed"
    assert recording.uplink_sha256 == hashlib.sha256(BIG + b"changed").hexdigest()
    assert [d["version"] for d in doubles.job.deferred] == [1, 2]
    assert not list((root / FOLDER).glob("*.part"))


async def test_same_size_different_content_is_not_a_repeat(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers, audios())
    files = audios()
    files["mixed"] = ("mixed.m4a", b"audio-mixeX", "audio/mp4")
    response = await upload(client, auth_headers, files)
    assert response.status_code == 201
    assert doubles.repository.created[0].version == 2


async def test_failure_mid_upload_leaves_no_part_or_orphan_folder(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = UploadFile.read
    calls = 0

    async def failing(self: UploadFile, size: int = -1) -> bytes:
        nonlocal calls
        calls += 1
        if calls > 4:
            raise OSError("disk failure")
        return await original(self, size)

    monkeypatch.setattr(UploadFile, "read", failing)
    with pytest.raises(OSError):
        _ = await upload(client, auth_headers, big_audios())
    assert list(root.rglob("*")) == []

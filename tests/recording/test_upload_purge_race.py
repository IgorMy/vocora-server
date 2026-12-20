import datetime
import shutil
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.recording import purge
from src.shared.config import Settings
from tests.recording.doubles import (
    Doubles,
    FakeRepository,
    fake_session_factory,
    make_recording,
)
from tests.recording.test_acceptance_core import FOLDER, NAMES, audios, upload

LONG_AGO = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(days=40)


@pytest.fixture
def root(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


def add_old_deleted(doubles: Doubles, root: Path) -> None:
    (root / FOLDER).mkdir()
    for name in NAMES:
        _ = (root / FOLDER / f"{name}.m4a").write_bytes(b"old")
    _ = doubles.repository.add(make_recording(folder=FOLDER, deleted_at=LONG_AGO))


async def test_upload_locks_a_deleted_row_before_touching_the_disk(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    add_old_deleted(doubles, root)
    seen: list[bool] = []
    doubles.repository.on_lock_folder = lambda _folder: seen.append(
        not any(root.glob(f"{FOLDER}/*.part"))
    )

    response = await upload(client, auth_headers)

    assert response.status_code == 201
    assert doubles.repository.calls == ["lock_by_folder"]
    assert seen == [True]


async def test_upload_does_not_lock_new_or_active_recordings(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    _ = await upload(client, auth_headers)
    doubles.repository.store[FOLDER].deleted_at = None
    _ = await upload(client, auth_headers, audios(b"-2"))

    assert doubles.repository.calls == []
    assert root.exists()


async def test_upload_after_the_purge_removed_the_row_creates_it_again(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
) -> None:
    add_old_deleted(doubles, root)

    def purge_wins(folder: str) -> None:
        shutil.rmtree(root / folder)
        del doubles.repository.store[folder]

    doubles.repository.on_lock_folder = purge_wins

    response = await upload(client, auth_headers)

    assert response.status_code == 201
    assert len(doubles.repository.created) == 1
    for name in NAMES:
        assert (root / FOLDER / f"{name}.m4a").read_bytes() == f"audio-{name}".encode()


async def test_purge_skips_a_row_reactivated_by_an_upload(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_old_deleted(doubles, root)
    response = await upload(client, auth_headers)
    assert response.status_code == 201

    def repository(_session: object) -> FakeRepository:
        return doubles.repository

    monkeypatch.setattr(purge, "RecordingRepository", repository)
    monkeypatch.setattr(purge, "get_session_factory", fake_session_factory)
    recording = doubles.repository.store[FOLDER]
    recording.deleted_at = LONG_AGO
    doubles.repository.on_lock = lambda r: setattr(r, "deleted_at", None)

    assert await purge.purge_deleted_recordings() == 0

    assert (root / FOLDER / "mixed.m4a").read_bytes() == b"audio-mixed"
    assert FOLDER in doubles.repository.store

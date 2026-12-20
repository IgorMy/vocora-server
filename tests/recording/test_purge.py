import datetime
from pathlib import Path

import pytest

from src.recording import purge
from src.recording.model import Recording
from src.recording.purge import UnsafeFolderError, resolve_inside
from src.shared.config import Settings
from tests.recording.doubles import (
    Doubles,
    FakeRepository,
    fake_session_factory,
    make_recording,
)

NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.UTC)


@pytest.fixture(autouse=True)
def purge_environment(
    doubles: Doubles, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_settings.recordings_dir.mkdir()
    monkeypatch.setattr(test_settings, "recording_purge_days", 30)
    monkeypatch.setattr(purge, "get_session_factory", fake_session_factory)

    def recording_repository(_session: object) -> FakeRepository:
        return doubles.repository

    monkeypatch.setattr(purge, "RecordingRepository", recording_repository)


def add_recording(
    doubles: Doubles, settings: Settings, folder: str, days: int | None
) -> Recording:
    path = settings.recordings_dir / folder
    path.mkdir(parents=True, exist_ok=True)
    _ = (path / "mixed.m4a").write_bytes(b"audio")
    deleted_at = None if days is None else NOW - datetime.timedelta(days=days)
    return doubles.repository.add(make_recording(folder=folder, deleted_at=deleted_at))


async def test_purges_recording_deleted_more_than_30_days_ago(
    doubles: Doubles, test_settings: Settings
) -> None:
    recording = add_recording(doubles, test_settings, "old", 31)

    assert await purge.purge_deleted_recordings(NOW) == 1

    assert not (test_settings.recordings_dir / "old").exists()
    assert doubles.repository.purged == [recording.id]


async def test_keeps_recording_deleted_less_than_30_days_ago(
    doubles: Doubles, test_settings: Settings
) -> None:
    _ = add_recording(doubles, test_settings, "recent", 29)

    assert await purge.purge_deleted_recordings(NOW) == 0

    assert (test_settings.recordings_dir / "recent" / "mixed.m4a").exists()
    assert "recent" in doubles.repository.store


async def test_keeps_active_recording(
    doubles: Doubles, test_settings: Settings
) -> None:
    _ = add_recording(doubles, test_settings, "active", None)

    assert await purge.purge_deleted_recordings(NOW) == 0

    assert (test_settings.recordings_dir / "active").exists()
    assert "active" in doubles.repository.store


async def test_does_not_purge_recording_reactivated_meanwhile(
    doubles: Doubles, test_settings: Settings
) -> None:
    _ = add_recording(doubles, test_settings, "back", 31)

    def reactivate(recording: Recording) -> None:
        recording.deleted_at = None

    doubles.repository.on_lock = reactivate

    assert await purge.purge_deleted_recordings(NOW) == 0

    assert (test_settings.recordings_dir / "back").exists()
    assert "back" in doubles.repository.store


async def test_folder_outside_recordings_dir_is_skipped_and_logged(
    doubles: Doubles,
    test_settings: Settings,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / "keep.txt").write_bytes(b"x")
    _ = doubles.repository.add(
        make_recording(
            folder="../outside", deleted_at=NOW - datetime.timedelta(days=40)
        )
    )
    _ = add_recording(doubles, test_settings, "fine", 40)

    with caplog.at_level("ERROR"):
        assert await purge.purge_deleted_recordings(NOW) == 1

    assert (outside / "keep.txt").exists()
    assert "../outside" in doubles.repository.store
    assert "fine" not in doubles.repository.store
    assert "Purge of recording" in caplog.text
    assert "Juan" not in caplog.text


@pytest.mark.usefixtures("test_settings")
async def test_missing_folder_still_deletes_the_record(
    doubles: Doubles,
) -> None:
    _ = doubles.repository.add(
        make_recording(folder="gone", deleted_at=NOW - datetime.timedelta(days=31))
    )

    assert await purge.purge_deleted_recordings(NOW) == 1
    assert doubles.repository.store == {}


async def test_purge_days_is_configurable(
    doubles: Doubles, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(test_settings, "recording_purge_days", 7)
    _ = add_recording(doubles, test_settings, "week", 8)

    assert await purge.purge_deleted_recordings(NOW) == 1
    assert doubles.repository.store == {}


async def test_failure_in_one_does_not_stop_the_others(
    doubles: Doubles, test_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    _ = add_recording(doubles, test_settings, "a", 40)
    _ = add_recording(doubles, test_settings, "b", 40)
    doubles.repository.purge_error = RuntimeError("db down")

    with caplog.at_level("ERROR"):
        assert await purge.purge_deleted_recordings(NOW) == 0

    assert caplog.text.count("Purge of recording") == 2


async def test_task_runs_the_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    async def fake_purge() -> int:
        calls.append(1)
        return 0

    monkeypatch.setattr(purge, "purge_deleted_recordings", fake_purge)

    await purge.purge_recordings_task(timestamp=0)

    assert calls == [1]


def test_resolve_inside_rejects_root_and_outside(test_settings: Settings) -> None:
    root = test_settings.recordings_dir
    root.mkdir(exist_ok=True)
    assert resolve_inside(root, "a") == root.resolve() / "a"
    for folder in (".", "", "../x", "a/../.."):
        with pytest.raises(UnsafeFolderError):
            _ = resolve_inside(root, folder)


def test_purge_task_is_registered_and_periodic() -> None:
    from src.shared.queue.app import queue_app

    assert "src.recording.purge" in queue_app.import_paths
    assert purge.purge_recordings_task.name == "purge_deleted_recordings"

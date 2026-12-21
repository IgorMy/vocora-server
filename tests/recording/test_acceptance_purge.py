import datetime
import importlib
import shutil
import uuid
from pathlib import Path
from typing import Protocol, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.recording import purge
from src.recording.model import Recording
from src.recording.repository import RecordingRepository
from src.shared.audit_change.model import AuditChange
from src.shared.config import Settings
from tests.recording.doubles import (
    Doubles,
    FakeRepository,
    fake_session_factory,
    make_recording,
)
from tests.recording.test_purge_repository import FakeSession

NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.UTC)


class PeriodicTaskLike(Protocol):
    @property
    def cron(self) -> str: ...


CONTACT = "Contacto-Sintetico-Zeta"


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


def candidate(folder: str, days: int = 40) -> Recording:
    return make_recording(
        folder=folder,
        contact=CONTACT,
        deleted_at=NOW - datetime.timedelta(days=days),
    )


async def test_audit_delete_of_system_has_no_contact_or_folder() -> None:
    recording = candidate("2026-12-20T10:00:00+00:00-" + CONTACT + "-incoming")
    recording.id = uuid.uuid4()
    session = FakeSession(recording)
    repository = RecordingRepository(cast(AsyncSession, cast(object, session)))

    locked = await repository.lock_purgeable(
        recording.id, NOW - datetime.timedelta(days=30)
    )
    assert locked is recording
    await repository.purge(recording, actor="system")

    [audit] = [i for i in session.added if isinstance(i, AuditChange)]
    assert (audit.operation, audit.actor) == ("delete", "system")
    assert audit.changes == {"id": str(recording.id)}
    dump = repr(audit.changes) + repr(audit.model_dump())
    assert CONTACT not in dump
    assert recording.folder not in dump


async def test_folder_equal_to_root_is_not_deleted(
    doubles: Doubles, test_settings: Settings
) -> None:
    root = test_settings.recordings_dir
    _ = (root / "survivor.txt").write_bytes(b"x")
    _ = doubles.repository.add(candidate("."))

    assert await purge.purge_deleted_recordings(NOW) == 0

    assert (root / "survivor.txt").exists()
    assert "." in doubles.repository.store


async def test_absolute_folder_outside_is_not_deleted(
    doubles: Doubles, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _ = (outside / "keep.txt").write_bytes(b"x")
    _ = doubles.repository.add(candidate(str(outside)))

    assert await purge.purge_deleted_recordings(NOW) == 0

    assert (outside / "keep.txt").exists()


async def test_symlinked_folder_pointing_outside_is_not_followed(
    doubles: Doubles,
    test_settings: Settings,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    outside = tmp_path / "sensitive"
    outside.mkdir()
    _ = (outside / "keep.txt").write_bytes(b"x")
    link = test_settings.recordings_dir / "link"
    link.symlink_to(outside, target_is_directory=True)
    _ = doubles.repository.add(candidate("link"))
    good = doubles.repository.add(candidate("good"))
    (test_settings.recordings_dir / "good").mkdir()

    with caplog.at_level("INFO"):
        assert await purge.purge_deleted_recordings(NOW) == 1

    assert (outside / "keep.txt").exists()
    assert link.is_symlink()
    assert "link" in doubles.repository.store
    assert doubles.repository.purged == [good.id]
    assert str(tmp_path) not in caplog.text
    assert "sensitive" not in caplog.text


async def test_logs_carry_no_paths_or_contact_on_success_and_failure(
    doubles: Doubles,
    test_settings: Settings,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = test_settings.recordings_dir
    name = "2026-12-20-" + CONTACT
    (root / name).mkdir()
    _ = (root / name / "mixed.m4a").write_bytes(b"x")
    _ = doubles.repository.add(candidate(name))
    _ = doubles.repository.add(candidate("../" + CONTACT + "-outside"))
    _ = (root / "z.m4a.1.part").write_bytes(b"x")

    with caplog.at_level("DEBUG"):
        _ = await purge.purge_deleted_recordings(NOW)

    assert CONTACT not in caplog.text
    assert str(tmp_path) not in caplog.text
    assert "mixed.m4a" not in caplog.text


async def test_logs_carry_no_paths_when_deleting_the_folder_fails(
    doubles: Doubles,
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = test_settings.recordings_dir
    (root / CONTACT).mkdir()

    def refuse(path: Path, *_a: object, **_k: object) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(shutil, "rmtree", refuse)
    _ = doubles.repository.add(candidate(CONTACT))

    with caplog.at_level("DEBUG"):
        assert await purge.purge_deleted_recordings(NOW) == 0

    assert CONTACT not in caplog.text
    assert str(tmp_path) not in caplog.text


def test_task_is_registered_in_import_paths_and_cron_is_loaded() -> None:
    from src.shared.queue.app import queue_app

    assert "src.recording.purge" in queue_app.import_paths
    for path in queue_app.import_paths or []:
        _ = importlib.import_module(path)
    registry = queue_app.periodic_registry
    periodic = cast(
        "dict[tuple[str, str], PeriodicTaskLike]",
        registry.periodic_tasks,
    )
    crons = {key[0]: item.cron for key, item in periodic.items()}
    assert crons["purge_deleted_recordings"] == "30 3 * * *"
    assert purge.purge_recordings_task.queueing_lock == "purge_deleted_recordings"


def test_no_migration_mentions_the_purge() -> None:
    root = Path(__file__).resolve().parents[2] / "alembic"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        assert "purge" not in text, path

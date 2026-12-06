from pathlib import Path

import pytest

from src.health.model import task
from src.health.model.task import run_integrity_check
from src.shared.transcription.manifest import write_manifest
from tests.health.model.fake_repository import FakeModelCheckRepository


def make_model(root: Path) -> Path:
    model_dir = root / "large-v3"
    model_dir.mkdir()
    _ = (model_dir / "model.bin").write_bytes(b"weights")
    return model_dir


async def test_integrity_check_ok(tmp_path: Path) -> None:
    """SDU-004 · RN-12.2: an intact model ends as an "ok" integrity check."""
    model_dir = make_model(tmp_path)
    _ = write_manifest(model_dir, "large-v3")
    repository = FakeModelCheckRepository()

    check = await run_integrity_check(repository, model_dir, "large-v3")  # pyright: ignore[reportArgumentType]

    assert check.kind == "integrity"
    assert check.status == "ok"
    assert check.duration_ms is not None


async def test_integrity_check_corrupted(tmp_path: Path) -> None:
    """SDU-004 · RN-12.2: an altered file ends as "corrupted" with that file."""
    model_dir = make_model(tmp_path)
    _ = write_manifest(model_dir, "large-v3")
    _ = (model_dir / "model.bin").write_bytes(b"altered")
    repository = FakeModelCheckRepository()

    check = await run_integrity_check(repository, model_dir, "large-v3")  # pyright: ignore[reportArgumentType]

    assert check.status == "corrupted"
    assert check.detail == {"files": ["model.bin"]}


async def test_integrity_check_without_manifest(tmp_path: Path) -> None:
    """SDU-004: without a manifest the check ends as an error, not running."""
    repository = FakeModelCheckRepository()

    check = await run_integrity_check(repository, make_model(tmp_path), "large-v3")  # pyright: ignore[reportArgumentType]

    assert check.status == "error"
    assert check.detail == {"error": "no_manifest"}


async def test_integrity_check_unexpected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SDU-004 criterio de rechazo: an exception never leaves the check running."""
    model_dir = make_model(tmp_path)
    _ = write_manifest(model_dir, "large-v3")

    def broken(*_: object) -> None:
        raise PermissionError

    monkeypatch.setattr(task, "verify_manifest", broken)
    repository = FakeModelCheckRepository()

    check = await run_integrity_check(repository, model_dir, "large-v3")  # pyright: ignore[reportArgumentType]

    assert check.status == "error"
    assert check.detail == {"error": "PermissionError"}


def test_integrity_task_in_model_queue() -> None:
    """SDU-004: the check runs in the model queue, never in recording."""
    assert task.verify_model_integrity.queue == "model"

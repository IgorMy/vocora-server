import datetime
from pathlib import Path

import faster_whisper
import pytest

from src.health.model.model import ModelCheck
from src.health.model.service import model_status
from src.shared.transcription.manifest import ModelManifest, build_manifest

FINISHED = datetime.datetime(2026, 12, 6, 4, 0, 30, tzinfo=datetime.UTC)


def make_model(root: Path) -> tuple[Path, ModelManifest]:
    model_dir = root / "large-v3"
    model_dir.mkdir()
    _ = (model_dir / "model.bin").write_bytes(b"weights")
    _ = (model_dir / "config.json").write_text("{}")
    return model_dir, build_manifest(model_dir, "large-v3")


def integrity(status: str, detail: dict[str, object] | None = None) -> ModelCheck:
    return ModelCheck.model_validate(
        {
            "kind": "integrity",
            "model": "large-v3",
            "status": status,
            "detail": detail,
            "finished_at": FINISHED,
            # After the manifest built in the test, so the check counts
            "created_at": datetime.datetime.now(tz=datetime.UTC)
            + datetime.timedelta(minutes=1),
        }
    )


def test_model_status_all_files_present(tmp_path: Path) -> None:
    """UT-12.01 · RN-12.1: every file of the manifest is there."""
    model_dir, manifest = make_model(tmp_path)

    result = model_status(model_dir, "large-v3", manifest, integrity("ok"))

    assert result.status == "ok"
    assert result.missing_files is None


def test_model_status_file_missing(tmp_path: Path) -> None:
    """UT-12.02 · RN-12.1: a file of the manifest is gone."""
    model_dir, manifest = make_model(tmp_path)
    (model_dir / "model.bin").unlink()

    result = model_status(model_dir, "large-v3", manifest, integrity("ok"))

    assert result.status == "missing"
    assert result.missing_files == ["model.bin"]


def test_model_status_folder_missing(tmp_path: Path) -> None:
    """UT-12.03 · RN-12.1: without the model folder, missing with no file list."""
    result = model_status(tmp_path / "large-v3", "large-v3", None, None)

    assert result.status == "missing"
    assert result.missing_files is None


def test_model_status_no_manifest(tmp_path: Path) -> None:
    """UT-12.04 · RN-12.2: files there but no manifest."""
    model_dir, _ = make_model(tmp_path)

    assert model_status(model_dir, "large-v3", None, None).status == "no_manifest"


def test_model_status_never_checked(tmp_path: Path) -> None:
    """UT-12.05 · RN-12.3: no integrity check yet -> present, pending."""
    model_dir, manifest = make_model(tmp_path)

    result = model_status(model_dir, "large-v3", manifest, None)

    assert result.status == "present"
    assert result.integrity is not None
    assert result.integrity.status == "pending"


@pytest.mark.parametrize("status", ["queued", "running"])
def test_model_status_check_running(tmp_path: Path, status: str) -> None:
    """UT-12.06 · RN-12.3: a check in progress -> present, running, without waiting."""
    model_dir, manifest = make_model(tmp_path)

    result = model_status(model_dir, "large-v3", manifest, integrity(status))

    assert result.status == "present"
    assert result.integrity is not None
    assert result.integrity.status == "running"


def test_model_status_check_ok(tmp_path: Path) -> None:
    """UT-12.07 · RN-12.2: last check ok -> ok with its date."""
    model_dir, manifest = make_model(tmp_path)

    result = model_status(model_dir, "large-v3", manifest, integrity("ok"))

    assert result.integrity is not None
    assert result.integrity.checked_at == FINISHED


def test_model_status_check_corrupted(tmp_path: Path) -> None:
    """UT-12.08 · RN-12.2: last check corrupted -> corrupted with the files."""
    model_dir, manifest = make_model(tmp_path)
    check = integrity("corrupted", {"files": ["model.bin"]})

    result = model_status(model_dir, "large-v3", manifest, check)

    assert result.status == "corrupted"
    assert result.integrity is not None
    assert result.integrity.files == ["model.bin"]


def test_model_status_never_loads_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UT-12.09 · RNF-12.2: the status never loads the model."""

    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("WhisperModel must not be loaded")

    monkeypatch.setattr(faster_whisper, "WhisperModel", forbidden)
    model_dir, manifest = make_model(tmp_path)

    for check in (None, integrity("running"), integrity("ok"), integrity("corrupted")):
        _ = model_status(model_dir, "large-v3", manifest, check)


def test_model_status_check_error(tmp_path: Path) -> None:
    """F-12: a check that failed (e.g. worker restarted) leaves the result unknown."""
    model_dir, manifest = make_model(tmp_path)

    result = model_status(model_dir, "large-v3", manifest, integrity("error"))

    assert result.status == "present"
    assert result.integrity is not None
    assert result.integrity.status == "error"


def test_model_status_check_older_than_manifest(tmp_path: Path) -> None:
    """F-12 caso límite: a check made before the current manifest no longer counts."""
    model_dir, manifest = make_model(tmp_path)
    old_check = integrity("corrupted", {"files": ["model.bin"]})
    old_check.created_at = manifest.created_at - datetime.timedelta(days=1)

    result = model_status(model_dir, "large-v3", manifest, old_check)

    assert result.status == "present"
    assert result.integrity is not None
    assert result.integrity.status == "pending"

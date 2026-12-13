import hashlib
from pathlib import Path

from src.shared.transcription.manifest import (
    build_manifest,
    manifest_path,
    read_manifest,
    sha512_file,
    verify_manifest,
    write_manifest,
)


def make_model(root: Path) -> Path:
    model_dir = root / "large-v3"
    model_dir.mkdir()
    _ = (model_dir / "model.bin").write_bytes(b"weights")
    _ = (model_dir / "config.json").write_text("{}")
    return model_dir


def test_build_manifest(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)

    manifest = build_manifest(model_dir, "large-v3")

    assert manifest.model == "large-v3"
    assert manifest.files == {
        "config.json": hashlib.sha512(b"{}").hexdigest(),
        "model.bin": hashlib.sha512(b"weights").hexdigest(),
    }


def test_build_manifest_relative_paths(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)
    (model_dir / "sub").mkdir()
    _ = (model_dir / "sub" / "extra.txt").write_text("x")

    manifest = build_manifest(model_dir, "large-v3")

    assert "sub/extra.txt" in manifest.files
    assert all(not Path(name).is_absolute() for name in manifest.files)


def test_sha512_file_in_chunks(tmp_path: Path) -> None:
    data = bytes(range(256)) * 1000
    path = tmp_path / "big.bin"
    _ = path.write_bytes(data)

    assert sha512_file(path, chunk_size=1000) == hashlib.sha512(data).hexdigest()


def test_write_and_read_manifest(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)

    path = write_manifest(model_dir, "large-v3")

    assert path == tmp_path / "large-v3.sha512.json"
    manifest = read_manifest(model_dir)
    assert manifest is not None
    assert manifest.files["model.bin"] == hashlib.sha512(b"weights").hexdigest()


def test_read_manifest_missing(tmp_path: Path) -> None:
    assert read_manifest(make_model(tmp_path)) is None
    assert manifest_path(tmp_path / "large-v3").name == "large-v3.sha512.json"


def test_verify_manifest_ok(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)
    manifest = build_manifest(model_dir, "large-v3")

    result = verify_manifest(model_dir, manifest)

    assert result.status == "ok"
    assert result.files == []


def test_verify_manifest_altered_file(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)
    manifest = build_manifest(model_dir, "large-v3")
    _ = (model_dir / "model.bin").write_bytes(b"weightz")

    result = verify_manifest(model_dir, manifest)

    assert result.status == "corrupted"
    assert result.files == ["model.bin"]


def test_verify_manifest_ignores_extra_files(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)
    manifest = build_manifest(model_dir, "large-v3")
    _ = (model_dir / "notes.txt").write_text("extra")

    assert verify_manifest(model_dir, manifest).status == "ok"


def test_verify_manifest_missing_file(tmp_path: Path) -> None:
    model_dir = make_model(tmp_path)
    manifest = build_manifest(model_dir, "large-v3")
    (model_dir / "config.json").unlink()

    result = verify_manifest(model_dir, manifest)

    assert result.status == "corrupted"
    assert result.files == ["config.json"]

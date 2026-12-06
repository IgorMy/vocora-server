"""
Manifest of the transcription model: the SHA-512 of every file, written when the
model is downloaded. The integrity check compares the files against it.
"""

import datetime
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from src.shared.config import settings

# Files are hashed in blocks: the model is ~3.5 GB and must never be read at once
CHUNK_SIZE = 1024 * 1024


class ModelManifest(BaseModel):
    model: str = Field()
    created_at: datetime.datetime = Field()
    # Path relative to the model folder (never absolute) -> SHA-512 in hex
    files: dict[str, str] = Field()


def sha512_file(path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha512()
    with path.open("rb") as file:
        while chunk := file.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(model_dir: Path, model: str) -> ModelManifest:
    """Hashes every file under model_dir, keyed by its path relative to it."""
    return ModelManifest(
        model=model,
        created_at=datetime.datetime.now(tz=datetime.UTC),
        files={
            path.relative_to(model_dir).as_posix(): sha512_file(path)
            for path in sorted(model_dir.rglob("*"))
            if path.is_file()
        },
    )


def manifest_path(model_dir: Path) -> Path:
    """Next to the model folder: data/models/large-v3 -> data/models/large-v3.sha512.json"""
    return model_dir.with_name(f"{model_dir.name}.sha512.json")


def write_manifest(model_dir: Path, model: str) -> Path:
    path = manifest_path(model_dir)
    manifest = build_manifest(model_dir, model)
    _ = path.write_text(json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n")
    return path


def read_manifest(model_dir: Path) -> ModelManifest | None:
    path = manifest_path(model_dir)
    if not path.is_file():
        return None
    return ModelManifest.model_validate_json(path.read_text())


class IntegrityResult(BaseModel):
    status: Literal["ok", "corrupted"] = Field()
    # Files of the manifest that are missing or whose SHA-512 differs
    files: list[str] = Field()


def verify_manifest(model_dir: Path, manifest: ModelManifest) -> IntegrityResult:
    """
    Compares every file listed in the manifest with its SHA-512 (RN-12.2).
    Files in the folder but not in the manifest are ignored. Slow on a real
    model (it reads ~3.5 GB): run it in the worker, never in a request.
    """
    failed = [
        name
        for name, expected in manifest.files.items()
        if not (model_dir / name).is_file() or sha512_file(model_dir / name) != expected
    ]
    return IntegrityResult(status="corrupted" if failed else "ok", files=failed)


if __name__ == "__main__":
    # make model_manifest: (re)creates the manifest of an already downloaded model
    model_dir = settings.whisper_model_path
    if not model_dir.is_dir():
        raise SystemExit(f"Model {settings.whisper_model} is not downloaded")
    print(f"Manifest written to {write_manifest(model_dir, settings.whisper_model)}")

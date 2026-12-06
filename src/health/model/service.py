import asyncio
import logging
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from src.health.model.model import ModelCheck
from src.health.model.repository import ModelCheckRepository
from src.health.model.schema import IntegrityInfo, ModelStatusResponse
from src.shared.config import settings
from src.shared.database.engine import SessionDep
from src.shared.transcription.manifest import ModelManifest, read_manifest

logger = logging.getLogger(__name__)


def missing_model_files(model_dir: Path, manifest: ModelManifest) -> list[str]:
    """Files listed in the manifest that are not in the model folder (RN-12.1)."""
    return [name for name in manifest.files if not (model_dir / name).is_file()]


def integrity_info(check: ModelCheck | None) -> IntegrityInfo:
    if check is None:
        return IntegrityInfo(status="pending", checked_at=None)
    if check.status in ("queued", "running"):
        return IntegrityInfo(status="running", checked_at=None)
    if check.status == "corrupted":
        files = check.detail.get("files") if check.detail else None
        return IntegrityInfo(
            status="corrupted",
            checked_at=check.finished_at,
            files=[str(f) for f in files] if isinstance(files, list) else [],
        )
    if check.status == "ok":
        return IntegrityInfo(status="ok", checked_at=check.finished_at)
    # The check itself failed (worker restarted, unreadable file...): result unknown
    return IntegrityInfo(status="error", checked_at=check.finished_at)


def model_status(
    model_dir: Path,
    model: str,
    manifest: ModelManifest | None,
    integrity: ModelCheck | None,
) -> ModelStatusResponse:
    """
    Decides the model status without loading it (RNF-12.2). Order: folder missing,
    no manifest, files of the manifest missing, then the last integrity check.
    """
    if not model_dir.is_dir():
        return ModelStatusResponse(status="missing", model=model, missing_files=None)
    if manifest is None:
        return ModelStatusResponse(status="no_manifest", model=model)
    missing = missing_model_files(model_dir, manifest)
    if missing:
        return ModelStatusResponse(status="missing", model=model, missing_files=missing)

    if integrity is not None and integrity.created_at < manifest.created_at:
        # Checked against an older manifest (model downloaded again): not valid now
        integrity = None
    info = integrity_info(integrity)
    if info.status == "ok":
        return ModelStatusResponse(status="ok", model=model, integrity=info)
    if info.status == "corrupted":
        return ModelStatusResponse(status="corrupted", model=model, integrity=info)
    return ModelStatusResponse(status="present", model=model, integrity=info)


async def model_status_service(session: SessionDep) -> ModelStatusResponse:
    """Used as a dependency of the router, so tests can replace it."""
    model_dir = settings.whisper_model_path
    model = settings.whisper_model
    try:
        # Only checks the files exist and reads the small manifest: never hashes
        manifest = await asyncio.to_thread(read_manifest, model_dir)
        integrity = await ModelCheckRepository(session).latest("integrity", model)
        return await asyncio.to_thread(
            model_status, model_dir, model, manifest, integrity
        )
    except OSError as exc:
        # E.g. the folder is mounted without read permission: never report "ok"
        logger.warning("Could not read the model folder: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Model folder not readable",
        ) from exc
    except (SQLAlchemyError, TimeoutError) as exc:
        logger.warning("Could not read the model checks: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc

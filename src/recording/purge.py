import asyncio
import datetime
import logging
import os
import shutil
import uuid
from pathlib import Path

from src.recording.constants import PARTIAL_MAX_AGE_SECONDS, PARTIAL_SUFFIX, PURGE_CRON
from src.recording.repository import RecordingRepository
from src.shared.config import settings
from src.shared.database.engine import get_session_factory
from src.shared.queue.app import queue_app

logger = logging.getLogger(__name__)


class UnsafeFolderError(Exception):
    pass


def resolve_inside(root: Path, folder: str) -> Path:
    resolved_root = root.resolve()
    candidate = resolved_root / folder
    if (
        candidate.name in {"", ".", ".."}
        or candidate.parent != resolved_root
        or candidate.is_symlink()
    ):
        raise UnsafeFolderError
    real = candidate.resolve()
    if real == resolved_root or real.parent != resolved_root:
        raise UnsafeFolderError
    return candidate


def remove_folder(root: Path, folder: str) -> None:
    resolved = resolve_inside(root, folder)
    if resolved.exists():
        shutil.rmtree(resolved)


def remove_orphan_partials(root: Path, now: float) -> int:
    resolved_root = root.resolve()
    if not resolved_root.is_dir():
        return 0
    removed = 0
    for directory, _dirs, files in os.walk(resolved_root, followlinks=False):
        parent = Path(directory)
        if not parent.resolve().is_relative_to(resolved_root):
            continue
        for name in files:
            if not name.endswith(PARTIAL_SUFFIX):
                continue
            path = parent / name
            try:
                info = path.lstat()
                if path.is_symlink() or now - info.st_mtime <= PARTIAL_MAX_AGE_SECONDS:
                    continue
                path.unlink()
                removed += 1
            except OSError:
                logger.warning("Could not remove an orphan partial file")
    return removed


async def purge_one(recording_id: uuid.UUID, cutoff: datetime.datetime) -> bool:
    async with get_session_factory()() as session:
        repository = RecordingRepository(session)
        recording = await repository.lock_purgeable(recording_id, cutoff)
        if recording is None:
            return False
        await asyncio.to_thread(
            remove_folder, settings.recordings_dir, recording.folder
        )
        await repository.purge(recording, actor="system")
        return True


async def purge_deleted_recordings(now: datetime.datetime | None = None) -> int:
    moment = now or datetime.datetime.now(tz=datetime.UTC)
    cutoff = moment - datetime.timedelta(days=settings.recording_purge_days)
    async with get_session_factory()() as session:
        candidates = await RecordingRepository(session).find_purgeable_ids(cutoff)

    purged = 0
    failed = 0
    for recording_id in candidates:
        try:
            if await purge_one(recording_id, cutoff):
                purged += 1
        except Exception as exc:
            failed += 1
            logger.error(
                "Purge of recording %s failed (%s)", recording_id, type(exc).__name__
            )
    logger.info(
        "Purged %s of %s candidate recordings (%s failed)",
        purged,
        len(candidates),
        failed,
    )
    partials = await asyncio.to_thread(
        remove_orphan_partials, settings.recordings_dir, moment.timestamp()
    )
    logger.info("Removed %s orphan partial files", partials)
    return purged


@queue_app.periodic(cron=PURGE_CRON)
@queue_app.task(
    name="purge_deleted_recordings",
    queue="recording",
    queueing_lock="purge_deleted_recordings",
)
async def purge_recordings_task(timestamp: int) -> None:  # pyright: ignore[reportUnusedParameter]
    _ = await purge_deleted_recordings()

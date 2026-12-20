import asyncio
import datetime
import logging
import shutil
import uuid
from pathlib import Path

from src.recording.constants import PURGE_CRON
from src.recording.repository import RecordingRepository
from src.shared.config import settings
from src.shared.database.engine import get_session_factory
from src.shared.queue.app import queue_app

logger = logging.getLogger(__name__)


class UnsafeFolderError(Exception):
    pass


def resolve_inside(root: Path, folder: str) -> Path:
    resolved_root = root.resolve()
    resolved = (root / folder).resolve()
    if resolved == resolved_root or not resolved.is_relative_to(resolved_root):
        raise UnsafeFolderError
    return resolved


def remove_folder(root: Path, folder: str) -> None:
    resolved = resolve_inside(root, folder)
    if resolved.exists():
        shutil.rmtree(resolved)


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
    for recording_id in candidates:
        try:
            if await purge_one(recording_id, cutoff):
                purged += 1
        except Exception:
            logger.exception("Purge of recording %s failed", recording_id)
    logger.info("Purged %s of %s candidate recordings", purged, len(candidates))
    return purged


@queue_app.periodic(cron=PURGE_CRON)
@queue_app.task(
    name="purge_deleted_recordings",
    queue="recording",
    queueing_lock="purge_deleted_recordings",
)
async def purge_recordings_task(timestamp: int) -> None:  # pyright: ignore[reportUnusedParameter]
    _ = await purge_deleted_recordings()

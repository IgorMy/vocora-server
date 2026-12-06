import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from procrastinate.exceptions import AlreadyEnqueued

from src.health.model.constants import INTEGRITY_CRON, MODEL_QUEUE
from src.health.model.model import ModelCheck
from src.health.model.repository import ModelCheckRepository
from src.shared.config import settings
from src.shared.database.engine import get_session_factory
from src.shared.queue.app import queue_app
from src.shared.transcription.manifest import read_manifest, verify_manifest
from src.shared.transcription.whisper import load_and_release_model

logger = logging.getLogger(__name__)


async def run_integrity_check(
    repository: ModelCheckRepository, model_dir: Path, model: str
) -> ModelCheck:
    """
    Checks the model files against the manifest and stores the result (RN-12.2).
    The check is always closed (ok, corrupted or error): it never stays running.
    """
    check = await repository.create(
        ModelCheck(kind="integrity", model=model, status="queued")
    )
    await repository.start(check.id)
    started = time.monotonic()
    try:
        manifest = await asyncio.to_thread(read_manifest, model_dir)
        if manifest is None:
            await repository.finish(
                check.id, status="error", duration_ms=0, detail={"error": "no_manifest"}
            )
            return check
        # Reading ~3.5 GB is blocking: keep the event loop (and the heartbeat) free
        result = await asyncio.to_thread(verify_manifest, model_dir, manifest)
        await repository.finish(
            check.id,
            status=result.status,
            duration_ms=_elapsed_ms(started),
            detail={"files": list(result.files)} if result.files else None,
        )
    except Exception as exc:
        logger.exception("Integrity check of model %s failed", model)
        await repository.finish(
            check.id,
            status="error",
            duration_ms=_elapsed_ms(started),
            detail={"error": type(exc).__name__},
        )
    return check


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


@queue_app.periodic(cron=INTEGRITY_CRON)
@queue_app.task(
    name="verify_model_integrity",
    queue=MODEL_QUEUE,
    # At most one waiting in the queue (startup and periodic defers don't pile up)
    queueing_lock="verify_model_integrity",
)
async def verify_model_integrity(timestamp: int) -> None:  # pyright: ignore[reportUnusedParameter]  # passed by the periodic deferrer
    async with get_session_factory()() as session:
        _ = await run_integrity_check(
            ModelCheckRepository(session),
            settings.whisper_model_path,
            settings.whisper_model,
        )


async def defer_integrity_check() -> None:
    """Queues an integrity check now (used when the worker starts)."""
    try:
        _ = await verify_model_integrity.defer_async(timestamp=int(time.time()))
    except AlreadyEnqueued:
        pass


async def run_load_test(
    repository: ModelCheckRepository,
    check_id: uuid.UUID,
    load: Callable[[], None] = load_and_release_model,
) -> None:
    """
    Loads the model and releases it, timing it (RN-13.1, RN-13.2). The check is
    always closed with ok or error; only the error type is stored, since loader
    messages may contain absolute paths.
    """
    await repository.start(check_id)
    started = time.monotonic()
    try:
        await asyncio.to_thread(load)
    except Exception as exc:
        logger.exception("Load test of the model failed")
        await repository.finish(
            check_id,
            status="error",
            duration_ms=_elapsed_ms(started),
            detail={"error": type(exc).__name__},
        )
        return
    await repository.finish(check_id, status="ok", duration_ms=_elapsed_ms(started))


# Named model_load_test (not test_*) so pytest never mistakes it for a test
@queue_app.task(name="test_model_load", queue=MODEL_QUEUE)
async def model_load_test(check_id: str) -> None:
    """Only deferred by POST /health/model/load: never periodic nor automatic."""
    async with get_session_factory()() as session:
        await run_load_test(ModelCheckRepository(session), uuid.UUID(check_id))

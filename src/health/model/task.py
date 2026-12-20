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
    queueing_lock="verify_model_integrity",
)
async def verify_model_integrity(timestamp: int) -> None:  # pyright: ignore[reportUnusedParameter]
    async with get_session_factory()() as session:
        _ = await run_integrity_check(
            ModelCheckRepository(session),
            settings.whisper_model_path,
            settings.whisper_model,
        )


async def defer_integrity_check() -> None:
    try:
        _ = await verify_model_integrity.defer_async(timestamp=int(time.time()))  # pyright: ignore[reportCallIssue, reportUnknownVariableType]
    except AlreadyEnqueued:
        pass


async def run_load_test(
    repository: ModelCheckRepository,
    check_id: uuid.UUID,
    load: Callable[[], None] = load_and_release_model,
) -> None:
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


@queue_app.task(name="test_model_load", queue=MODEL_QUEUE)
async def model_load_test(check_id: str) -> None:
    async with get_session_factory()() as session:
        await run_load_test(ModelCheckRepository(session), uuid.UUID(check_id))

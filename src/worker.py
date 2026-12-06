import asyncio
import logging

from src.health.model.constants import MODEL_QUEUE
from src.health.model.repository import ModelCheckRepository
from src.health.model.task import defer_integrity_check
from src.shared.database.engine import (
    close_database,
    get_session_factory,
    init_database,
)
from src.shared.queue.app import queue_app

logger = logging.getLogger(__name__)


async def close_orphan_checks() -> None:
    """Model checks left queued/running by a previous worker can't finish anymore."""
    async with get_session_factory()() as session:
        closed = await ModelCheckRepository(session).fail_active("worker_restarted")
    if closed:
        logger.warning("Closed %s model checks left by a previous worker", closed)


async def main() -> None:
    await init_database()
    try:
        async with queue_app.open_async():
            await close_orphan_checks()
            await defer_integrity_check()
            # Concurrency 1 (procrastinate's default): one job at a time across both
            # queues, so a model check never runs at the same time as a transcription
            await queue_app.run_worker_async(queues=["recording", MODEL_QUEUE])
    finally:
        await close_database()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

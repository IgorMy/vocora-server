import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from src.health.model.load_schema import LoadTestResponse
from src.health.model.model import ModelCheck
from src.health.model.repository import ModelCheckRepository
from src.health.model.task import model_load_test
from src.health.worker.repository import read_worker_snapshot
from src.health.worker.service import worker_status
from src.shared.config import settings
from src.shared.database.engine import SessionDep

logger = logging.getLogger(__name__)

Defer = Callable[[uuid.UUID], Awaitable[None]]


def to_response(check: ModelCheck) -> LoadTestResponse:
    error = check.detail.get("error") if check.detail else None
    return LoadTestResponse(
        status=check.status if check.status in ("queued", "running", "ok") else "error",
        check_id=check.id,
        started_at=check.started_at,
        finished_at=check.finished_at,
        duration_ms=check.duration_ms,
        error=str(error) if error is not None else None,
    )


async def request_load_test(
    repository: ModelCheckRepository, model: str, worker_alive: bool, defer: Defer
) -> LoadTestResponse:
    """
    Queues a load test in the worker (RN-13.1). Never two at a time, and never
    queued without a live worker to run it.
    """
    if not worker_alive:
        # Whatever was left queued/running won't finish: close it
        _ = await repository.fail_active("worker_down", kind="load")
        return LoadTestResponse(status="worker_down")
    active = await repository.active("load", model)
    if active is not None:
        return LoadTestResponse(status="already_running", check_id=active.id)
    check = await repository.create(
        ModelCheck(kind="load", model=model, status="queued")
    )
    await defer(check.id)
    return LoadTestResponse(status="queued", check_id=check.id)


async def get_load_test(
    repository: ModelCheckRepository, model: str, worker_alive: bool
) -> LoadTestResponse:
    """Last load test (RN-13.2). One left active by a dead worker is closed as error."""
    check = await repository.latest("load", model)
    if check is None:
        return LoadTestResponse(status="never_run")
    if check.status in ("queued", "running") and not worker_alive:
        _ = await repository.fail_active("worker_down", check_id=check.id)
        check = await repository.get(check.id)
        assert check is not None
    return to_response(check)


async def _defer(check_id: uuid.UUID) -> None:
    _ = await model_load_test.defer_async(check_id=str(check_id))


async def _worker_alive(session: SessionDep) -> bool:
    return worker_status(await read_worker_snapshot(session)).status != "down"


def _unavailable(exc: Exception) -> HTTPException:
    logger.warning("Load test: database unavailable: %s", type(exc).__name__)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable"
    )


async def request_load_test_service(session: SessionDep) -> LoadTestResponse:
    """Dependency of POST /health/model/load, so tests can replace it."""
    try:
        return await request_load_test(
            ModelCheckRepository(session),
            settings.whisper_model,
            await _worker_alive(session),
            _defer,
        )
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        raise _unavailable(exc) from exc


async def get_load_test_service(session: SessionDep) -> LoadTestResponse:
    """Dependency of GET /health/model/load, so tests can replace it."""
    try:
        return await get_load_test(
            ModelCheckRepository(session),
            settings.whisper_model,
            await _worker_alive(session),
        )
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        raise _unavailable(exc) from exc

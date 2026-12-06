import datetime
import gc
import uuid
from pathlib import Path

import faster_whisper
import pytest

from src.health.model import task
from src.health.model.load_service import get_load_test, request_load_test
from src.health.model.model import ModelCheck
from src.health.model.service import model_status
from src.health.model.task import model_load_test, run_load_test
from src.health.worker.schema import WorkerSnapshot
from src.health.worker.service import worker_status
from src.shared.transcription import whisper
from tests.health.model.fake_repository import FakeModelCheckRepository


class Deferred:
    """Records the load tests queued instead of sending them to procrastinate."""

    def __init__(self) -> None:
        self.check_ids: list[uuid.UUID] = []

    async def __call__(self, check_id: uuid.UUID) -> None:
        self.check_ids.append(check_id)


def load_check(status: str, minutes_ago: int = 0) -> ModelCheck:
    return ModelCheck.model_validate(
        {
            "kind": "load",
            "model": "large-v3",
            "status": status,
            "created_at": datetime.datetime.now(tz=datetime.UTC)
            - datetime.timedelta(minutes=minutes_ago),
        }
    )


async def test_request_load_test_queued() -> None:
    """UT-13.01 · RN-13.1: worker alive and nothing running -> queued."""
    repository = FakeModelCheckRepository()
    deferred = Deferred()

    result = await request_load_test(repository, "large-v3", True, deferred)  # pyright: ignore[reportArgumentType]

    assert result.status == "queued"
    assert deferred.check_ids == [result.check_id]
    assert result.check_id is not None
    assert repository.checks[result.check_id].status == "queued"


@pytest.mark.parametrize("status", ["queued", "running"])
async def test_request_load_test_already_running(status: str) -> None:
    """UT-13.02 · RN-13.1: never two load tests at a time."""
    repository = FakeModelCheckRepository()
    active = await repository.create(load_check(status))
    deferred = Deferred()

    result = await request_load_test(repository, "large-v3", True, deferred)  # pyright: ignore[reportArgumentType]

    assert result.status == "already_running"
    assert result.check_id == active.id
    assert deferred.check_ids == []


async def test_request_load_test_worker_down() -> None:
    """UT-13.03 · RN-13.1: with the worker down nothing is queued."""
    repository = FakeModelCheckRepository()
    deferred = Deferred()

    result = await request_load_test(repository, "large-v3", False, deferred)  # pyright: ignore[reportArgumentType]

    assert result.status == "worker_down"
    assert deferred.check_ids == []
    assert repository.checks == {}


def test_load_task_in_model_queue() -> None:
    """UT-13.04 · RNF-13.2: the load test goes to the model queue, not recording."""
    assert model_load_test.queue == "model"
    assert model_load_test.name == "test_model_load"


async def test_run_load_test_ok() -> None:
    """UT-13.05 · RN-13.2: a successful load ends as ok with its duration."""
    repository = FakeModelCheckRepository()
    check = await repository.create(load_check("queued"))

    await run_load_test(repository, check.id, load=lambda: None)  # pyright: ignore[reportArgumentType]

    assert check.status == "ok"
    assert check.duration_ms is not None


async def test_run_load_test_error() -> None:
    """UT-13.06 · RN-13.2: a failed load ends as error with its cause."""
    repository = FakeModelCheckRepository()
    check = await repository.create(load_check("queued"))

    def broken() -> None:
        raise MemoryError

    await run_load_test(repository, check.id, load=broken)  # pyright: ignore[reportArgumentType]

    assert check.status == "error"
    assert check.detail == {"error": "MemoryError"}


@pytest.mark.parametrize("fails", [False, True])
def test_load_and_release_model_frees_memory(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    """UT-13.07 · RN-13.1: the loaded model is released (del + gc.collect)."""
    collected: list[bool] = []

    class FakeModel:
        def __init__(self, *_: object, **__: object) -> None:
            if fails:
                raise RuntimeError("cannot load")

    monkeypatch.setattr(whisper, "WhisperModel", FakeModel)
    monkeypatch.setattr(gc, "collect", lambda: collected.append(True) or 0)

    if fails:
        with pytest.raises(RuntimeError):
            whisper.load_and_release_model()
    else:
        whisper.load_and_release_model()

    assert collected == [True]


async def test_get_load_test_never_run() -> None:
    """UT-13.08 · RN-13.2: without load tests -> never_run."""
    result = await get_load_test(FakeModelCheckRepository(), "large-v3", True)  # pyright: ignore[reportArgumentType]

    assert result.status == "never_run"


async def test_get_load_test_latest() -> None:
    """UT-13.09 · RN-13.2: the most recent load test is returned."""
    repository = FakeModelCheckRepository()
    _ = await repository.create(load_check("error", minutes_ago=10))
    latest = await repository.create(load_check("ok", minutes_ago=1))

    result = await get_load_test(repository, "large-v3", True)  # pyright: ignore[reportArgumentType]

    assert result.status == "ok"
    assert result.check_id == latest.id


async def test_other_checks_never_load_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UT-13.10 · RNF-13.1: worker status, model status and integrity never load it."""

    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("WhisperModel must not be loaded")

    monkeypatch.setattr(faster_whisper, "WhisperModel", forbidden)
    monkeypatch.setattr(whisper, "WhisperModel", forbidden)
    model_dir = tmp_path / "large-v3"
    model_dir.mkdir()

    _ = worker_status(
        WorkerSnapshot(
            now=datetime.datetime.now(tz=datetime.UTC), heartbeats=[], jobs=[]
        )
    )
    _ = model_status(model_dir, "large-v3", None, None)
    _ = await task.run_integrity_check(
        FakeModelCheckRepository(), model_dir, "large-v3"
    )  # pyright: ignore[reportArgumentType]


async def test_get_load_test_orphan_closed() -> None:
    """UT-13.15 · RN-13.2: a running test with the worker down is closed as error."""
    repository = FakeModelCheckRepository()
    check = await repository.create(load_check("running"))

    result = await get_load_test(repository, "large-v3", False)  # pyright: ignore[reportArgumentType]

    assert result.status == "error"
    assert result.error == "worker_down"
    assert check.status == "error"


async def test_worker_start_closes_orphans(monkeypatch: pytest.MonkeyPatch) -> None:
    """UT-13.16 · RN-13.2: on start, the worker closes checks left queued/running."""
    import src.worker

    repository = FakeModelCheckRepository()
    queued = await repository.create(load_check("queued"))
    done = await repository.create(load_check("ok"))

    class Session:
        async def __aenter__(self) -> "Session":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(src.worker, "get_session_factory", lambda: Session)
    monkeypatch.setattr(src.worker, "ModelCheckRepository", lambda _: repository)

    await src.worker.close_orphan_checks()

    assert queued.status == "error"
    assert queued.detail == {"error": "worker_restarted"}
    assert done.status == "ok"

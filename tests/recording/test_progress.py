import asyncio
import datetime
import uuid

import pytest

from src.recording.progress import TranscriptionProgress, publish_progress

START = datetime.datetime(2026, 12, 13, 12, 0, tzinfo=datetime.UTC)


class Clock:
    def __init__(self) -> None:
        self.now: datetime.datetime = START

    def __call__(self) -> datetime.datetime:
        return self.now


class FakeProgressRepository:
    def __init__(self, fail: bool = False) -> None:
        self.fail: bool = fail
        self.writes: list[tuple[int, datetime.datetime | None]] = []

    async def set_progress(
        self,
        recording_id: uuid.UUID,  # pyright: ignore[reportUnusedParameter]
        version: int,  # pyright: ignore[reportUnusedParameter]
        progress: int,
        estimated_finish_at: datetime.datetime | None,
    ) -> None:
        if self.fail:
            raise ConnectionError("database down")
        self.writes.append((progress, estimated_finish_at))


def test_snapshot_before_transcribing() -> None:
    """Loading the model and detecting the language can't be measured."""
    assert TranscriptionProgress().snapshot() == (0, None)


def test_snapshot_estimates_from_the_pace_so_far() -> None:
    clock = Clock()
    progress = TranscriptionProgress(clock)
    progress.update(0.0)

    clock.now = START + datetime.timedelta(seconds=60)
    progress.update(0.25)

    # 25 % in 60 s: the other 75 % takes 180 s more
    assert progress.snapshot() == (25, clock.now + datetime.timedelta(seconds=180))


def test_snapshot_keeps_100_for_done() -> None:
    """Whisper finishing is not the end: the turns are built after it."""
    clock = Clock()
    progress = TranscriptionProgress(clock)
    progress.update(0.0)
    clock.now = START + datetime.timedelta(seconds=10)
    progress.update(1.0)

    assert progress.snapshot().percent == 99


async def wait_for_writes(repository: FakeProgressRepository, count: int) -> None:
    for _ in range(200):
        if len(repository.writes) >= count:
            return
        await asyncio.sleep(0.005)
    pytest.fail(f"expected {count} writes, got {repository.writes}")


async def test_publish_writes_only_when_the_percent_changes() -> None:
    repository = FakeProgressRepository()
    progress = TranscriptionProgress()
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(repository, uuid.uuid4(), 1, progress, stop, 0.01)  # pyright: ignore[reportArgumentType]
    )

    # Several ticks at 0 % (already written by the task): nothing
    await asyncio.sleep(0.05)
    assert repository.writes == []

    progress.update(0.0)
    progress.update(0.4)
    await wait_for_writes(repository, 1)
    # Same percent for several ticks: still one write
    await asyncio.sleep(0.05)
    stop.set()
    await task

    assert [percent for percent, _ in repository.writes] == [40]
    assert repository.writes[0][1] is not None


async def test_publish_stops_right_away() -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(
            FakeProgressRepository(),  # pyright: ignore[reportArgumentType]
            uuid.uuid4(),
            1,
            TranscriptionProgress(),
            stop,
            60,
        )
    )
    await asyncio.sleep(0)
    stop.set()

    await asyncio.wait_for(task, timeout=1)


async def test_publish_survives_a_failed_write() -> None:
    """Progress must never stop a transcription."""
    repository = FakeProgressRepository(fail=True)
    progress = TranscriptionProgress()
    progress.update(0.0)
    progress.update(0.5)
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(repository, uuid.uuid4(), 1, progress, stop, 0.01)  # pyright: ignore[reportArgumentType]
    )

    await asyncio.sleep(0.03)
    repository.fail = False
    await wait_for_writes(repository, 1)
    stop.set()
    await task

    assert repository.writes[0][0] == 50

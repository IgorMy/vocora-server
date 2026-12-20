import asyncio
import datetime
import uuid

import pytest

from src.recording.progress import (
    SpeedMemory,
    TranscriptionAborted,
    TranscriptionProgress,
    publish_progress,
)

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


def seconds(value: float) -> datetime.timedelta:
    return datetime.timedelta(seconds=value)


def test_snapshot_before_transcribing() -> None:
    assert TranscriptionProgress(memory=SpeedMemory()).snapshot() == (0, None)


def test_first_window_without_a_known_speed_waits() -> None:
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(60)
    progress.advance(0, 30)
    clock.now = START + seconds(20)

    assert progress.snapshot() == (0, None)


def test_first_window_moves_with_the_remembered_speed() -> None:
    clock = Clock()
    memory = SpeedMemory()
    memory.seconds_per_speech_second = 2.0
    progress = TranscriptionProgress(clock, memory)
    progress.start(60)
    progress.advance(0, 30)
    clock.now = START + seconds(20)

    assert progress.snapshot() == (16, clock.now + seconds(100))


def test_never_moves_past_the_window_in_progress() -> None:
    clock = Clock()
    memory = SpeedMemory()
    memory.seconds_per_speech_second = 2.0
    progress = TranscriptionProgress(clock, memory)
    progress.start(60)
    progress.advance(0, 30)
    clock.now = START + seconds(500)

    assert progress.snapshot().percent == 50


def test_the_pace_of_this_transcription_replaces_the_remembered_one() -> None:
    clock = Clock()
    memory = SpeedMemory()
    memory.seconds_per_speech_second = 10.0
    progress = TranscriptionProgress(clock, memory)
    progress.start(60)
    clock.now = START + seconds(30)
    progress.advance(30, 60)

    assert memory.seconds_per_speech_second == 1.0
    assert progress.snapshot() == (50, clock.now + seconds(30))
    clock.now += seconds(15)
    assert progress.snapshot() == (75, clock.now + seconds(15))


def test_keeps_100_for_done() -> None:
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(60)
    clock.now = START + seconds(60)
    progress.advance(60, 60)

    assert progress.snapshot().percent == 99


def test_no_speech_at_all() -> None:
    progress = TranscriptionProgress(memory=SpeedMemory())
    progress.start(0)

    assert progress.snapshot() == (0, None)


async def wait_for_writes(repository: FakeProgressRepository, count: int) -> None:
    for _ in range(200):
        if len(repository.writes) >= count:
            return
        await asyncio.sleep(0.005)
    pytest.fail(f"expected {count} writes, got {repository.writes}")


async def test_publish_writes_only_when_the_percent_changes() -> None:
    repository = FakeProgressRepository()
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(10)
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(repository, uuid.uuid4(), 1, progress, stop, 0.01)
    )

    await asyncio.sleep(0.05)
    assert repository.writes == []

    clock.now = START + seconds(8)
    progress.advance(4, 4)
    await wait_for_writes(repository, 1)
    await asyncio.sleep(0.05)
    stop.set()
    await task

    assert [percent for percent, _ in repository.writes] == [40]
    assert repository.writes[0][1] is not None


async def test_publish_stops_right_away() -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(
            FakeProgressRepository(),
            uuid.uuid4(),
            1,
            TranscriptionProgress(memory=SpeedMemory()),
            stop,
            60,
        )
    )
    await asyncio.sleep(0)
    stop.set()

    await asyncio.wait_for(task, timeout=1)


async def test_publish_survives_a_failed_write() -> None:
    repository = FakeProgressRepository(fail=True)
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(10)
    clock.now = START + seconds(5)
    progress.advance(5, 5)
    stop = asyncio.Event()
    task = asyncio.create_task(
        publish_progress(repository, uuid.uuid4(), 1, progress, stop, 0.01)
    )

    await asyncio.sleep(0.03)
    repository.fail = False
    await wait_for_writes(repository, 1)
    stop.set()
    await task

    assert repository.writes[0][0] == 50


def test_progress_raises_when_abort_requested() -> None:
    aborted = False
    progress = TranscriptionProgress(
        Clock(), SpeedMemory(), should_abort=lambda: aborted
    )
    progress.start(10.0)
    progress.advance(1.0, 2.0)

    aborted = True

    with pytest.raises(TranscriptionAborted):
        progress.advance(2.0, 3.0)

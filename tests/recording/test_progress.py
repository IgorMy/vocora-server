import asyncio
import datetime
import uuid

import pytest

from src.recording.progress import (
    SpeedMemory,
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
    """Loading the model and detecting the language can't be measured."""
    assert TranscriptionProgress(memory=SpeedMemory()).snapshot() == (0, None)


def test_first_window_without_a_known_speed_waits() -> None:
    """No speed yet (first transcription after a restart): 0 % and no estimate."""
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(60)
    progress.advance(0, 30)
    clock.now = START + seconds(20)

    assert progress.snapshot() == (0, None)


def test_first_window_moves_with_the_remembered_speed() -> None:
    """2 s per second of speech, from the last transcription: 20 s in is 10 s done."""
    clock = Clock()
    memory = SpeedMemory()
    memory.seconds_per_speech_second = 2.0
    progress = TranscriptionProgress(clock, memory)
    progress.start(60)
    progress.advance(0, 30)
    clock.now = START + seconds(20)

    # 10 of 60 s of speech; the other 50 s take 100 s
    assert progress.snapshot() == (16, clock.now + seconds(100))


def test_never_moves_past_the_window_in_progress() -> None:
    """A window slower than expected holds at its end until its segments come."""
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

    # The first 30 s of speech took 30 s: 1 s per second, kept for the next one
    assert memory.seconds_per_speech_second == 1.0
    assert progress.snapshot() == (50, clock.now + seconds(30))
    clock.now += seconds(15)
    assert progress.snapshot() == (75, clock.now + seconds(15))


def test_keeps_100_for_done() -> None:
    """Whisper finishing is not the end: the turns are built after it."""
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
        publish_progress(repository, uuid.uuid4(), 1, progress, stop, 0.01)  # pyright: ignore[reportArgumentType]
    )

    # Several ticks at 0 % (already written by the task): nothing
    await asyncio.sleep(0.05)
    assert repository.writes == []

    clock.now = START + seconds(8)
    # limit == done: nothing to move towards, the percent stays at 40
    progress.advance(4, 4)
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
            TranscriptionProgress(memory=SpeedMemory()),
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
    clock = Clock()
    progress = TranscriptionProgress(clock, SpeedMemory())
    progress.start(10)
    clock.now = START + seconds(5)
    progress.advance(5, 5)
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

import asyncio
import datetime
import logging
import threading
import uuid
from collections.abc import Callable
from typing import NamedTuple, Protocol

logger = logging.getLogger(__name__)

MAX_TRANSCRIBING_PERCENT = 99


class ProgressRepository(Protocol):
    async def set_progress(
        self,
        recording_id: uuid.UUID,
        version: int,
        progress: int,
        estimated_finish_at: datetime.datetime | None,
    ) -> None: ...


class TranscriptionAborted(Exception):
    pass


class ProgressSnapshot(NamedTuple):
    percent: int
    estimated_finish_at: datetime.datetime | None


def _now() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.UTC)


class SpeedMemory:
    def __init__(self) -> None:
        self.seconds_per_speech_second: float | None = None


last_speed = SpeedMemory()


class TranscriptionProgress:
    def __init__(
        self,
        clock: Callable[[], datetime.datetime] = _now,
        memory: SpeedMemory = last_speed,
        should_abort: Callable[[], bool] = lambda: False,
    ) -> None:
        self._should_abort: Callable[[], bool] = should_abort
        self._clock: Callable[[], datetime.datetime] = clock
        self._memory: SpeedMemory = memory
        self._lock: threading.Lock = threading.Lock()
        self._total: float | None = None
        self._started_at: datetime.datetime | None = None
        self._done: float = 0.0
        self._limit: float = 0.0
        self._advanced_at: datetime.datetime | None = None

    def _check_abort(self) -> None:
        if self._should_abort():
            raise TranscriptionAborted

    def start(self, total: float) -> None:
        self._check_abort()
        with self._lock:
            self._total = total
            self._started_at = self._advanced_at = self._clock()

    def advance(self, done: float, limit: float) -> None:
        self._check_abort()
        with self._lock:
            now = self._clock()
            self._done, self._limit, self._advanced_at = done, limit, now
            if done > 0 and self._started_at is not None:
                self._memory.seconds_per_speech_second = (
                    now - self._started_at
                ).total_seconds() / done

    def snapshot(self) -> ProgressSnapshot:
        with self._lock:
            total, done, limit = self._total, self._done, self._limit
            advanced_at = self._advanced_at
        if not total or advanced_at is None:
            return ProgressSnapshot(0, None)

        now = self._clock()
        speed = self._memory.seconds_per_speech_second
        estimate = done
        if speed:
            moved = (now - advanced_at).total_seconds() / speed
            estimate = min(done + moved, limit)
        percent = min(int(estimate / total * 100), MAX_TRANSCRIBING_PERCENT)
        if not speed:
            return ProgressSnapshot(percent, None)
        remaining = datetime.timedelta(seconds=(total - estimate) * speed)
        return ProgressSnapshot(percent, now + remaining)


async def publish_progress(
    repository: ProgressRepository,
    recording_id: uuid.UUID,
    version: int,
    progress: TranscriptionProgress,
    stop: asyncio.Event,
    interval_seconds: float,
) -> None:
    written = 0
    while not stop.is_set():
        try:
            _ = await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass
        else:
            return

        snapshot = progress.snapshot()
        if snapshot.percent == written:
            continue
        try:
            await repository.set_progress(
                recording_id, version, snapshot.percent, snapshot.estimated_finish_at
            )
            written = snapshot.percent
        except Exception as exc:
            logger.warning("Could not save the progress of %s: %s", recording_id, exc)

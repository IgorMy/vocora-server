import asyncio
import datetime
import logging
import threading
import uuid
from collections.abc import Callable
from typing import NamedTuple, Protocol

logger = logging.getLogger(__name__)

# 100 only once the recording is done: building the turns comes after Whisper
MAX_TRANSCRIBING_PERCENT = 99


class ProgressRepository(Protocol):
    async def set_progress(
        self,
        recording_id: uuid.UUID,
        version: int,
        progress: int,
        estimated_finish_at: datetime.datetime | None,
    ) -> None: ...


class ProgressSnapshot(NamedTuple):
    percent: int
    estimated_finish_at: datetime.datetime | None


def _now() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.UTC)


class SpeedMemory:
    """
    Seconds the worker takes to transcribe one second of speech, as measured
    in the last transcription. It lets the first window of the next one move
    before any of its segments arrive. Only in memory: lost when the worker
    restarts, so the first transcription after that moves in windows.
    """

    def __init__(self) -> None:
        self.seconds_per_speech_second: float | None = None


last_speed = SpeedMemory()


class TranscriptionProgress:
    """
    Progress of one transcription in seconds of speech (ProgressListener of
    transcribe_files). The Whisper thread calls `start` and `advance`; the
    event loop reads it with `snapshot`.

    Segments only arrive when a 30 s window ends, so between them the progress
    moves with the time passed at the measured speed, never past the end of
    the window in progress, and the real value replaces it when the segments come.
    """

    def __init__(
        self,
        clock: Callable[[], datetime.datetime] = _now,
        memory: SpeedMemory = last_speed,
    ) -> None:
        self._clock: Callable[[], datetime.datetime] = clock
        self._memory: SpeedMemory = memory
        # Both threads touch several fields that must be read together
        self._lock: threading.Lock = threading.Lock()
        self._total: float | None = None
        # When the transcription itself started: loading the model and
        # detecting the language can't be measured and are left out
        self._started_at: datetime.datetime | None = None
        self._done: float = 0.0
        self._limit: float = 0.0
        self._advanced_at: datetime.datetime | None = None

    def start(self, total: float) -> None:
        with self._lock:
            self._total = total
            self._started_at = self._advanced_at = self._clock()

    def advance(self, done: float, limit: float) -> None:
        with self._lock:
            now = self._clock()
            self._done, self._limit, self._advanced_at = done, limit, now
            if done > 0 and self._started_at is not None:
                # The pace of this transcription replaces the remembered one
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
    """
    Every `interval_seconds` writes the progress if the percent changed, until
    `stop` is set. The estimate is only refreshed along with the percent:
    between steps the one already written still holds.
    A failed write is logged and skipped: progress must never stop a transcription.
    """
    # The task already set 0 when the processing started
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

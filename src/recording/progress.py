import asyncio
import datetime
import logging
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


class TranscriptionProgress:
    """
    Progress of one transcription, shared between the Whisper thread, which
    calls `update`, and the event loop, which reads it with `snapshot`.
    Each side only assigns or reads whole attributes, safe under the GIL.
    """

    def __init__(self, clock: Callable[[], datetime.datetime] = _now) -> None:
        self._clock: Callable[[], datetime.datetime] = clock
        self._fraction: float = 0.0
        # When the transcription itself started: loading the model and
        # detecting the language before it would skew the estimate
        self._started_at: datetime.datetime | None = None

    def update(self, fraction: float) -> None:
        if self._started_at is None:
            self._started_at = self._clock()
        self._fraction = fraction

    def snapshot(self) -> ProgressSnapshot:
        fraction = self._fraction
        percent = min(int(fraction * 100), MAX_TRANSCRIBING_PERCENT)
        if self._started_at is None or fraction <= 0:
            return ProgressSnapshot(percent, None)
        now = self._clock()
        # What is left takes as long, proportionally, as what is done
        remaining = (now - self._started_at) * ((1 - fraction) / fraction)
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

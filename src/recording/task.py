import asyncio
import datetime
import uuid
from pathlib import Path

from procrastinate import JobContext, RetryStrategy
from procrastinate.exceptions import JobAborted
from pydantic import JsonValue

from src.recording.constants import SPEAKER
from src.recording.progress import (
    TranscriptionAborted,
    TranscriptionProgress,
    publish_progress,
)
from src.recording.repository import RecordingRepository
from src.recording.schema.segment import RecordingSegment
from src.recording.schema.update import RecordingUpdate
from src.shared.audit_request.model import LogEntry
from src.shared.config import settings
from src.shared.database.engine import get_session_factory
from src.shared.queue.app import queue_app
from src.shared.transcription.schema import Transcription
from src.shared.transcription.whisper import transcribe_files


@queue_app.task(
    name="process_recording",
    queue="recording",
    retry=RetryStrategy(max_attempts=3, exponential_wait=10),
    pass_context=True,
)
async def process_recording(
    context: JobContext, recording_id: str, version: int
) -> None:
    if context.should_abort():
        raise JobAborted

    async with get_session_factory()() as session:
        repository = RecordingRepository(session)
        recording = await repository.get(uuid.UUID(recording_id))

        if (
            recording is None
            or recording.version != version
            or recording.deleted_at is not None
        ):
            return

        process_log: list[dict[str, JsonValue]] = [
            *recording.process_log,
            LogEntry(
                timestamp=datetime.datetime.now(tz=datetime.UTC),
                level="INFO",
                event="Processing started",
                extra={"version": version},
            ).model_dump(mode="json", exclude_none=True),
        ]
        await repository.update(
            recording.id,
            RecordingUpdate(
                status="transcribing",
                attempts=recording.attempts + 1,
                error=None,
                progress=0,
                estimated_finish_at=None,
                process_log=process_log,
            ),
            actor="system",
        )

        try:
            folder = settings.recordings_dir / recording.folder
            channels: dict[SPEAKER, Path] = {
                "uplink": folder / f"uplink{recording.audio_format}",
                "downlink": folder / f"downlink{recording.audio_format}",
            }
            language, transcriptions = await _transcribe_with_progress(
                recording.id,
                version,
                context,
                folder / f"mixed{recording.audio_format}",
                channels,
            )
            if context.should_abort():
                raise TranscriptionAborted
            segments = _build_turns(transcriptions)
            duration_seconds = max(t.duration_seconds for t in transcriptions.values())
            dialogue = "\n".join(
                f"[{int(segment.start) // 60:02d}:{int(segment.start) % 60:02d}] "
                + f"{'Yo' if segment.speaker == 'uplink' else recording.contact}: "
                + segment.text
                for segment in segments
            )
        except TranscriptionAborted:
            raise JobAborted from None
        except asyncio.CancelledError as cancelled:
            if context.should_abort():
                raise JobAborted from cancelled
            raise
        except Exception as exc:
            process_log.append(
                LogEntry(
                    timestamp=datetime.datetime.now(tz=datetime.UTC),
                    level="ERROR",
                    event="Processing failed",
                    extra={"error": str(exc)},
                ).model_dump(mode="json", exclude_none=True)
            )
            await repository.update(
                recording.id,
                RecordingUpdate(
                    status="failed",
                    error=str(exc),
                    estimated_finish_at=None,
                    process_log=process_log,
                ),
                actor="system",
            )
            raise

        process_log.append(
            LogEntry(
                timestamp=datetime.datetime.now(tz=datetime.UTC),
                level="INFO",
                event="Processing finished",
                extra={
                    "language": language,
                    "duration_seconds": duration_seconds,
                    "segments": len(segments),
                },
            ).model_dump(mode="json", exclude_none=True)
        )
        await repository.update(
            recording.id,
            RecordingUpdate(
                status="done",
                progress=100,
                estimated_finish_at=None,
                transcription=dialogue,
                segments=[segment.model_dump() for segment in segments],
                language=language,
                duration_seconds=duration_seconds,
                processed_at=datetime.datetime.now(tz=datetime.UTC),
                process_log=process_log,
            ),
            actor="system",
        )


async def _transcribe_with_progress(
    recording_id: uuid.UUID,
    version: int,
    context: JobContext,
    language_source: Path,
    channels: dict[SPEAKER, Path],
) -> tuple[str, dict[SPEAKER, Transcription]]:
    progress = TranscriptionProgress(should_abort=context.should_abort)
    stop = asyncio.Event()
    async with get_session_factory()() as session:
        publisher = asyncio.create_task(
            publish_progress(
                RecordingRepository(session),
                recording_id,
                version,
                progress,
                stop,
                settings.progress_interval_seconds,
            )
        )
        try:
            return await asyncio.to_thread(
                transcribe_files, language_source, channels, progress
            )
        finally:
            stop.set()
            await publisher


def _build_turns(
    transcriptions: dict[SPEAKER, Transcription],
) -> list[RecordingSegment]:
    words: list[tuple[float, float, SPEAKER, str]] = sorted(
        (
            (word.start, word.end, speaker, word.text)
            for speaker, transcription in transcriptions.items()
            for segment in transcription.segments
            for word in segment.words
        ),
        key=lambda word: word[0],
    )

    turns: list[RecordingSegment] = []
    for start, end, speaker, text in words:
        last = turns[-1] if turns else None
        if last is not None and last.speaker == speaker:
            last.end = end
            last.text += text
        else:
            turns.append(
                RecordingSegment(speaker=speaker, start=start, end=end, text=text)
            )

    for turn in turns:
        turn.text = turn.text.strip()
    return turns

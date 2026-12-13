# faster-whisper ships without type information
# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false
import ctypes
import gc
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from faster_whisper import WhisperModel, decode_audio
from faster_whisper.vad import VadOptions, get_speech_timestamps

from src.shared.config import settings
from src.shared.transcription.schema import (
    TranscribedSegment,
    TranscribedWord,
    Transcription,
)

# Whisper decodes the speech in windows of up to 30 s: the segments of a
# window all arrive together when it ends, nothing comes out in between
WINDOW_SECONDS = 30.0
SAMPLING_RATE = 16000

# Speech parts of an audio, in seconds: (start, end)
SpeechChunks = list[tuple[float, float]]


class ProgressListener(Protocol):
    """Follows a transcription, measured in seconds of speech of all the files."""

    def start(self, total: float) -> None:
        """The transcription begins: `total` seconds of speech to transcribe."""
        ...

    def advance(self, done: float, limit: float) -> None:
        """`done` seconds are transcribed; the window in progress ends at `limit`."""
        ...


def transcribe_files[K](
    language_source: Path,
    files: Mapping[K, Path],
    progress: ProgressListener | None = None,
) -> tuple[str, dict[K, Transcription]]:
    """
    Detects the language on `language_source` and transcribes every file with it.
    Blocking and CPU heavy: call it with asyncio.to_thread.

    The model (~3.5 GB) is loaded here and released before returning, so the
    worker only holds that memory while it is transcribing.

    `progress` is called from this thread. It starts after loading the model
    and detecting the language, which can't be measured, and counts seconds of
    speech: each file weighs the speech it has, so a channel that is mostly
    silence barely counts, however long it is.
    """
    model = WhisperModel(
        str(settings.whisper_model_path),
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        cpu_threads=settings.whisper_cpu_threads,
    )
    try:
        language = _detect_language(model, language_source)
        if progress is None:
            return language, {
                key: _transcribe(model, path, language) for key, path in files.items()
            }

        # The speech of every file is measured before starting, to know the total
        speech = {key: _speech_chunks(path) for key, path in files.items()}
        progress.start(sum(_speech_seconds(chunks) for chunks in speech.values()))
        transcriptions: dict[K, Transcription] = {}
        offset = 0.0
        for key, path in files.items():
            file_progress = _FileProgress(progress, offset, speech[key])
            transcriptions[key] = _transcribe(model, path, language, file_progress)
            offset += file_progress.length
        return language, transcriptions
    finally:
        del model
        _ = gc.collect()
        # glibc keeps freed memory in its own pools instead of returning it to
        # the system; malloc_trim hands it back so the process really shrinks
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except OSError:
            pass


def load_and_release_model() -> None:
    """
    Loads the model as a transcription would and releases it right away.
    Used by the on-demand load test (F-13); blocking, call it with asyncio.to_thread.
    """
    try:
        model = WhisperModel(
            str(settings.whisper_model_path),
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
            cpu_threads=settings.whisper_cpu_threads,
        )
        del model
    finally:
        # Also on error: a load that fails half way may leave memory allocated
        _release_memory()


def _release_memory() -> None:
    _ = gc.collect()
    # glibc keeps freed memory in its own pools instead of returning it to
    # the system; malloc_trim hands it back so the process really shrinks
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def _speech_chunks(audio: Path) -> SpeechChunks:
    """
    The speech parts Whisper will transcribe: the same VAD, with the same
    options, that model.transcribe runs with vad_filter=True. Silero is fast,
    a small cost next to the transcription.
    """
    samples = decode_audio(str(audio), sampling_rate=SAMPLING_RATE)
    assert not isinstance(samples, tuple)
    return [
        (chunk["start"] / SAMPLING_RATE, chunk["end"] / SAMPLING_RATE)
        for chunk in get_speech_timestamps(samples, VadOptions())
    ]


def _speech_seconds(chunks: SpeechChunks) -> float:
    return sum(end - start for start, end in chunks)


def _speech_until(chunks: SpeechChunks, moment: float) -> float:
    """Seconds of speech from the start of the audio up to `moment`."""
    return sum(max(0.0, min(moment, end) - start) for start, end in chunks)


class _FileProgress:
    """Reports the progress of one file as seconds of speech of all of them."""

    def __init__(
        self, listener: ProgressListener, offset: float, chunks: SpeechChunks
    ) -> None:
        self.listener: ProgressListener = listener
        # Seconds of speech of the files transcribed before this one
        self.offset: float = offset
        self.chunks: SpeechChunks = chunks
        self.length: float = _speech_seconds(chunks)

    def reached(self, moment: float) -> None:
        """The transcription of this file got to `moment` of its audio."""
        position = min(_speech_until(self.chunks, moment), self.length)
        self.listener.advance(
            self.offset + position,
            self.offset + min(position + WINDOW_SECONDS, self.length),
        )


def _detect_language(model: WhisperModel, audio: Path) -> str:
    """Looks at up to 3 chunks of 30 s of speech instead of only the first one."""
    samples = decode_audio(str(audio))
    # decode_audio only returns a tuple of channels with split_stereo=True
    assert not isinstance(samples, tuple)
    language, _, _ = model.detect_language(
        samples, vad_filter=True, language_detection_segments=3
    )
    return language


def _transcribe(
    model: WhisperModel,
    audio: Path,
    language: str,
    progress: _FileProgress | None = None,
) -> Transcription:
    """
    vad_filter skips the silences, which in a single call channel is about half the audio.
    word_timestamps gives the time of every word: a segment can span several
    sentences separated by pauses, too coarse to interleave two channels.

    The progress is the speech up to where the last segment ends: it moves
    once per 30 s window, when its segments arrive, and never goes back.
    """
    if progress is not None:
        progress.reached(0.0)
    segments, info = model.transcribe(
        str(audio), vad_filter=True, language=language, word_timestamps=True
    )
    transcribed: list[TranscribedSegment] = []
    # segments is a lazy generator: the transcription actually runs here
    for s in segments:
        transcribed.append(
            TranscribedSegment(
                start=s.start,
                end=s.end,
                text=s.text.strip(),
                words=[
                    TranscribedWord(start=w.start, end=w.end, text=w.word)
                    for w in s.words or []
                ],
            )
        )
        if progress is not None:
            progress.reached(s.end)
    if progress is not None:
        progress.reached(info.duration)
    return Transcription(
        language=info.language,
        language_probability=info.language_probability,
        duration_seconds=info.duration,
        segments=transcribed,
    )

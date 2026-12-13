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

WINDOW_SECONDS = 30.0
SAMPLING_RATE = 16000

SpeechChunks = list[tuple[float, float]]


class ProgressListener(Protocol):
    def start(self, total: float) -> None: ...

    def advance(self, done: float, limit: float) -> None: ...


def transcribe_files[K](
    language_source: Path,
    files: Mapping[K, Path],
    progress: ProgressListener | None = None,
) -> tuple[str, dict[K, Transcription]]:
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
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except OSError:
            pass


def load_and_release_model() -> None:
    try:
        model = WhisperModel(
            str(settings.whisper_model_path),
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
            cpu_threads=settings.whisper_cpu_threads,
        )
        del model
    finally:
        _release_memory()


def _release_memory() -> None:
    _ = gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def _speech_chunks(audio: Path) -> SpeechChunks:
    samples = decode_audio(str(audio), sampling_rate=SAMPLING_RATE)
    assert not isinstance(samples, tuple)
    return [
        (chunk["start"] / SAMPLING_RATE, chunk["end"] / SAMPLING_RATE)
        for chunk in get_speech_timestamps(samples, VadOptions())
    ]


def _speech_seconds(chunks: SpeechChunks) -> float:
    return sum(end - start for start, end in chunks)


def _speech_until(chunks: SpeechChunks, moment: float) -> float:
    return sum(max(0.0, min(moment, end) - start) for start, end in chunks)


class _FileProgress:
    def __init__(
        self, listener: ProgressListener, offset: float, chunks: SpeechChunks
    ) -> None:
        self.listener: ProgressListener = listener
        self.offset: float = offset
        self.chunks: SpeechChunks = chunks
        self.length: float = _speech_seconds(chunks)

    def reached(self, moment: float) -> None:
        position = min(_speech_until(self.chunks, moment), self.length)
        self.listener.advance(
            self.offset + position,
            self.offset + min(position + WINDOW_SECONDS, self.length),
        )


def _detect_language(model: WhisperModel, audio: Path) -> str:
    samples = decode_audio(str(audio))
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
    if progress is not None:
        progress.reached(0.0)
    segments, info = model.transcribe(
        str(audio), vad_filter=True, language=language, word_timestamps=True
    )
    transcribed: list[TranscribedSegment] = []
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

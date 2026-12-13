# faster-whisper ships without type information
# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false
import ctypes
import gc
from collections.abc import Callable, Mapping
from pathlib import Path

from faster_whisper import WhisperModel, decode_audio

from src.shared.config import settings
from src.shared.transcription.schema import (
    TranscribedSegment,
    TranscribedWord,
    Transcription,
)

# Receives how much of the work is done, from 0.0 to 1.0
ProgressCallback = Callable[[float], None]


def transcribe_files[K](
    language_source: Path,
    files: Mapping[K, Path],
    on_progress: ProgressCallback | None = None,
) -> tuple[str, dict[K, Transcription]]:
    """
    Detects the language on `language_source` and transcribes every file with it.
    Blocking and CPU heavy: call it with asyncio.to_thread.

    The model (~3.5 GB) is loaded here and released before returning, so the
    worker only holds that memory while it is transcribing.

    `on_progress` is called from this thread: 0.0 when the first file starts
    (after loading the model and detecting the language, which can't be
    measured), then as each segment is transcribed, up to 1.0. Every file
    weighs the same: the channels of a call last the same.
    """
    model = WhisperModel(
        str(settings.whisper_model_path),
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        cpu_threads=settings.whisper_cpu_threads,
    )
    try:
        language = _detect_language(model, language_source)
        return language, {
            key: _transcribe(
                model, path, language, _file_progress(on_progress, index, len(files))
            )
            for index, (key, path) in enumerate(files.items())
        }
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


def _file_progress(
    on_progress: ProgressCallback | None, index: int, total: int
) -> ProgressCallback | None:
    """Turns the progress of the file at `index` into the progress of all of them."""
    if on_progress is None:
        return None
    return lambda fraction: on_progress((index + fraction) / total)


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
    on_progress: ProgressCallback | None = None,
) -> Transcription:
    """
    vad_filter skips the silences, which in a single call channel is about half the audio.
    word_timestamps gives the time of every word: a segment can span several
    sentences separated by pauses, too coarse to interleave two channels.

    The progress is how far into the audio the last segment ends: it jumps over
    the silences VAD skips, so it moves in steps, but never goes back.
    """
    if on_progress is not None:
        on_progress(0.0)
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
        if on_progress is not None and info.duration > 0:
            on_progress(min(s.end / info.duration, 1.0))
    if on_progress is not None:
        on_progress(1.0)
    return Transcription(
        language=info.language,
        language_probability=info.language_probability,
        duration_seconds=info.duration,
        segments=transcribed,
    )

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from src.shared.transcription import whisper
from src.shared.transcription.whisper import transcribe_files

RATE = whisper.SAMPLING_RATE


@dataclass
class FakeSegment:
    start: float
    end: float
    text: str
    words: list[object] = field(default_factory=list)


@dataclass
class FakeInfo:
    duration: float
    language: str = "es"
    language_probability: float = 0.99


class FakeWhisperModel:
    """Segments ending at 2.5 s, 5 s (in a silence) and 8 s of a 10 s audio."""

    def __init__(self, *_: object, **__: object) -> None:
        pass

    def detect_language(self, *_: object, **__: object) -> tuple[str, float, None]:
        return "es", 0.99, None

    def transcribe(
        self, *_: object, **__: object
    ) -> tuple[Iterator[FakeSegment], FakeInfo]:
        segments = [
            FakeSegment(0.0, 2.5, " uno"),
            FakeSegment(3.0, 5.0, " dos"),
            FakeSegment(6.0, 8.0, " tres"),
        ]
        return iter(segments), FakeInfo(duration=10.0)


class RecordingListener:
    def __init__(self) -> None:
        self.total: float | None = None
        self.advances: list[tuple[float, float]] = []

    def start(self, total: float) -> None:
        self.total = total

    def advance(self, done: float, limit: float) -> None:
        self.advances.append((done, limit))


# Speech of each fake file, in samples: "talk" has 0-4 s and 6-10 s, "quiet" none
SPEECH = {
    "talk": [{"start": 0, "end": 4 * RATE}, {"start": 6 * RATE, "end": 10 * RATE}],
    "quiet": [],
}


@pytest.fixture(autouse=True)
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(whisper, "WhisperModel", FakeWhisperModel)
    # The fake audio is the file's name, so the fake VAD knows which one it is
    monkeypatch.setattr(whisper, "decode_audio", lambda path, **_: Path(path).stem)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    monkeypatch.setattr(
        whisper,
        "get_speech_timestamps",
        lambda audio, _: SPEECH.get(audio, []),  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    )


def test_progress_counts_seconds_of_speech(tmp_path: Path) -> None:
    """
    Each file has 8 s of speech. The segment ending at 5 s, in the 4-6 s
    silence, counts the 4 s of speech before it. The window in progress ends
    30 s later, or at the end of the file's speech if that comes first.
    """
    listener = RecordingListener()

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "talk.mp3", "downlink": tmp_path / "talk.mp3"},
        listener,
    )

    assert listener.total == 16
    assert listener.advances == [
        (0, 8),
        (2.5, 8),
        (4, 8),
        (6, 8),
        (8, 8),
        (8, 16),
        (10.5, 16),
        (12, 16),
        (14, 16),
        (16, 16),
    ]


def test_a_silent_channel_barely_counts(tmp_path: Path) -> None:
    """Weights follow the speech, not the audio length: a mostly silent channel used to take half."""
    listener = RecordingListener()

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "quiet.mp3", "downlink": tmp_path / "talk.mp3"},
        listener,
    )

    assert listener.total == 8
    # The quiet channel never moves the progress
    assert {done for done, _ in listener.advances[:5]} == {0}
    assert listener.advances[-1] == (8, 8)


def test_progress_never_goes_back(tmp_path: Path) -> None:
    listener = RecordingListener()

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "talk.mp3", "downlink": tmp_path / "talk.mp3"},
        listener,
    )

    done = [d for d, _ in listener.advances]
    assert done == sorted(done)


def test_progress_is_optional(tmp_path: Path) -> None:
    language, transcriptions = transcribe_files(
        tmp_path / "mixed.mp3", {"uplink": tmp_path / "talk.mp3"}
    )

    assert language == "es"
    assert [s.text for s in transcriptions["uplink"].segments] == ["uno", "dos", "tres"]

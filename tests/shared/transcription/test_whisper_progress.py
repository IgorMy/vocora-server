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
    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    def detect_language(
        self, *_args: object, **_kwargs: object
    ) -> tuple[str, float, None]:
        return "es", 0.99, None

    def transcribe(
        self, *_args: object, **_kwargs: object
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


SPEECH = {
    "talk": [{"start": 0, "end": 4 * RATE}, {"start": 6 * RATE, "end": 10 * RATE}],
    "quiet": [],
}


@pytest.fixture(autouse=True)
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(whisper, "WhisperModel", FakeWhisperModel)
    monkeypatch.setattr(whisper, "decode_audio", lambda path, **_: Path(path).stem)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    monkeypatch.setattr(
        whisper,
        "get_speech_timestamps",
        lambda audio, _: SPEECH.get(audio, []),  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    )


def test_progress_counts_seconds_of_speech(tmp_path: Path) -> None:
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
    listener = RecordingListener()

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "quiet.mp3", "downlink": tmp_path / "talk.mp3"},
        listener,
    )

    assert listener.total == 8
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

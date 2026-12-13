from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from src.shared.transcription import whisper
from src.shared.transcription.whisper import transcribe_files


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
    """Three segments ending at 2.5 s, 5 s and 8 s of a 10 s audio."""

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


@pytest.fixture(autouse=True)
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(whisper, "WhisperModel", FakeWhisperModel)
    monkeypatch.setattr(whisper, "decode_audio", lambda *_, **__: [0.0])  # pyright: ignore[reportUnknownLambdaType]


def test_progress_covers_both_channels_in_order(tmp_path: Path) -> None:
    """Each channel is half: 0 -> 0.5 for the first, 0.5 -> 1 for the second."""
    reported: list[float] = []

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "uplink.mp3", "downlink": tmp_path / "downlink.mp3"},
        reported.append,
    )

    assert reported == [0.0, 0.125, 0.25, 0.4, 0.5, 0.5, 0.625, 0.75, 0.9, 1.0]


def test_progress_never_goes_back(tmp_path: Path) -> None:
    reported: list[float] = []

    _ = transcribe_files(
        tmp_path / "mixed.mp3",
        {"uplink": tmp_path / "uplink.mp3", "downlink": tmp_path / "downlink.mp3"},
        reported.append,
    )

    assert reported == sorted(reported)


def test_progress_is_optional(tmp_path: Path) -> None:
    language, transcriptions = transcribe_files(
        tmp_path / "mixed.mp3", {"uplink": tmp_path / "uplink.mp3"}
    )

    assert language == "es"
    assert [s.text for s in transcriptions["uplink"].segments] == ["uno", "dos", "tres"]

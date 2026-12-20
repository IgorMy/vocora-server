import asyncio
import datetime
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import override

import pytest
from procrastinate.exceptions import JobAborted

from src.recording import task
from src.recording.constants import SPEAKER
from src.recording.model import Recording
from src.recording.progress import TranscriptionProgress
from src.recording.task import process_recording
from src.shared.config import Settings
from src.shared.transcription.schema import (
    TranscribedSegment,
    TranscribedWord,
    Transcription,
)
from tests.recording.doubles import (
    FakeJobContext,
    FakeRepository,
    fake_session_factory,
    make_recording,
)


def transcription(
    words: list[tuple[float, float, str]], duration: float = 10.0
) -> Transcription:
    return Transcription(
        language="es",
        language_probability=0.99,
        duration_seconds=duration,
        segments=[
            TranscribedSegment(
                start=words[0][0] if words else 0.0,
                end=words[-1][1] if words else 0.0,
                text="".join(w[2] for w in words),
                words=[TranscribedWord(start=a, end=b, text=t) for a, b, t in words],
            )
        ]
        if words
        else [],
    )


class Transcriber:
    def __init__(self, error: Exception | None = None) -> None:
        self.error: Exception | None = error
        self.checkpoints: int = 0
        self.on_checkpoint: Callable[[int], None] | None = None
        self.calls: list[tuple[Path, dict[SPEAKER, Path]]] = []
        self.result: dict[SPEAKER, Transcription] = {
            "uplink": transcription([(0.0, 0.5, " Hola"), (0.5, 1.0, " qué tal")]),
            "downlink": transcription(
                [(2.0, 2.5, " Bien"), (2.5, 3.0, " gracias")], 12.5
            ),
        }

    def __call__(
        self,
        language_source: Path,
        channels: dict[SPEAKER, Path],
        progress: TranscriptionProgress,
    ) -> tuple[str, dict[SPEAKER, Transcription]]:
        self.calls.append((language_source, channels))
        for index in range(self.checkpoints):
            progress.advance(float(index), float(index + 1))
            if self.on_checkpoint is not None:
                self.on_checkpoint(index)
        if self.error is not None:
            raise self.error
        return "es", self.result


class Scenario:
    def __init__(self, repository: FakeRepository, transcriber: Transcriber) -> None:
        self.context: FakeJobContext = FakeJobContext()
        self.repository: FakeRepository = repository
        self.transcriber: Transcriber = transcriber

    def add(self, **overrides: object) -> Recording:
        recording = self.repository.add(make_recording(**overrides))
        return recording

    async def run(self, recording: Recording, version: int | None = None) -> None:
        await process_recording(
            self.context.as_context(),
            str(recording.id),
            recording.version if version is None else version,
        )


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch, test_settings: Settings) -> Scenario:
    repository = FakeRepository()
    transcriber = Transcriber()

    def repository_factory(_session: object) -> FakeRepository:
        return repository

    monkeypatch.setattr(task, "RecordingRepository", repository_factory)
    monkeypatch.setattr(task, "get_session_factory", fake_session_factory)
    monkeypatch.setattr(task, "transcribe_files", transcriber)
    monkeypatch.setattr(test_settings, "progress_interval_seconds", 0.01)
    return Scenario(repository, transcriber)


async def test_discards_unknown_recording(scenario: Scenario) -> None:
    await process_recording(scenario.context.as_context(), str(uuid.uuid4()), 1)

    assert scenario.repository.updates == []
    assert scenario.transcriber.calls == []


async def test_discards_other_version(scenario: Scenario) -> None:
    recording = scenario.add(version=2)

    await scenario.run(recording, version=1)

    assert scenario.repository.updates == []
    assert scenario.transcriber.calls == []
    assert recording.status == "pending"


async def test_discards_deleted_recording(scenario: Scenario) -> None:
    recording = scenario.add(
        deleted_at=datetime.datetime(2026, 12, 21, tzinfo=datetime.UTC)
    )

    await scenario.run(recording)

    assert scenario.repository.updates == []
    assert scenario.transcriber.calls == []
    assert recording.status == "pending"


async def test_done_stores_dialogue_segments_and_log(
    scenario: Scenario, test_settings: Settings
) -> None:
    recording = scenario.add()

    await scenario.run(recording)

    assert recording.status == "done"
    assert recording.attempts == 1
    assert recording.progress == 100
    assert recording.error is None
    assert recording.language == "es"
    assert recording.duration_seconds == 12.5
    assert recording.processed_at is not None
    assert recording.transcription == (
        "[00:00] Yo: Hola qué tal\n[00:02] Juan: Bien gracias"
    )
    assert recording.segments == [
        {"speaker": "uplink", "start": 0.0, "end": 1.0, "text": "Hola qué tal"},
        {"speaker": "downlink", "start": 2.0, "end": 3.0, "text": "Bien gracias"},
    ]
    assert [e["event"] for e in recording.process_log] == [
        "Processing started",
        "Processing finished",
    ]
    folder = test_settings.recordings_dir / recording.folder
    assert scenario.transcriber.calls == [
        (
            folder / "mixed.m4a",
            {"uplink": folder / "uplink.m4a", "downlink": folder / "downlink.m4a"},
        )
    ]


async def test_failure_marks_failed_and_reraises(scenario: Scenario) -> None:
    scenario.transcriber.error = RuntimeError("modelo caído")
    recording = scenario.add()

    with pytest.raises(RuntimeError, match="modelo caído"):
        await scenario.run(recording)

    assert recording.status == "failed"
    assert recording.error == "modelo caído"
    assert recording.attempts == 1
    assert recording.transcription is None
    assert [e["event"] for e in recording.process_log] == [
        "Processing started",
        "Processing failed",
    ]


async def test_retries_count_attempts_and_clear_previous_error(
    scenario: Scenario,
) -> None:
    scenario.transcriber.error = RuntimeError("fallo 1")
    recording = scenario.add()
    with pytest.raises(RuntimeError):
        await scenario.run(recording)
    assert recording.status == "failed"

    scenario.transcriber.error = None
    await scenario.run(recording)

    assert recording.status == "done"
    assert recording.attempts == 2
    assert recording.error is None


async def test_three_failures_count_attempts_and_end_failed(scenario: Scenario) -> None:
    scenario.transcriber.error = RuntimeError("siempre falla")
    recording = scenario.add()

    for expected in (1, 2, 3):
        with pytest.raises(RuntimeError):
            await scenario.run(recording)
        assert recording.attempts == expected
        assert recording.status == "failed"

    assert process_recording.retry_strategy is not None
    assert getattr(process_recording.retry_strategy, "max_attempts") == 3  # noqa: B009


async def test_abort_before_start_discards_without_touching_recording(
    scenario: Scenario,
) -> None:
    scenario.context.aborted = True
    recording = scenario.add()

    with pytest.raises(JobAborted):
        await scenario.run(recording)

    assert scenario.repository.updates == []
    assert scenario.transcriber.calls == []
    assert recording.status == "pending"


async def test_abort_in_progress_stops_without_saving_or_failing(
    scenario: Scenario,
) -> None:
    scenario.transcriber.checkpoints = 3
    scenario.transcriber.on_checkpoint = lambda index: setattr(
        scenario.context, "aborted", index == 0
    )
    recording = scenario.add()

    with pytest.raises(JobAborted):
        await scenario.run(recording)

    assert recording.status == "transcribing"
    assert recording.transcription is None
    assert recording.error is None
    assert recording.processed_at is None
    assert [e["event"] for e in recording.process_log] == ["Processing started"]


async def test_abort_after_transcription_discards_result(
    scenario: Scenario,
) -> None:
    scenario.transcriber.checkpoints = 1
    scenario.transcriber.on_checkpoint = lambda _index: setattr(
        scenario.context, "abort_after_checks", scenario.context.checks
    )
    recording = scenario.add()

    with pytest.raises(JobAborted):
        await scenario.run(recording)

    assert recording.status == "transcribing"
    assert recording.transcription is None
    assert recording.segments is None


class BlockingTranscriber(Transcriber):
    def __init__(self) -> None:
        super().__init__()
        self.started: threading.Event = threading.Event()
        self.release: threading.Event = threading.Event()

    @override
    def __call__(
        self,
        language_source: Path,
        channels: dict[SPEAKER, Path],
        progress: TranscriptionProgress,
    ) -> tuple[str, dict[SPEAKER, Transcription]]:
        self.started.set()
        _ = self.release.wait(5)
        return super().__call__(language_source, channels, progress)


async def cancel_running(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch, *, abort: bool
) -> BaseException:
    blocking = BlockingTranscriber()
    monkeypatch.setattr(task, "transcribe_files", blocking)
    recording = scenario.add()
    running = asyncio.create_task(scenario.run(recording))
    while not blocking.started.is_set():
        await asyncio.sleep(0.01)
    scenario.context.aborted = abort
    _ = running.cancel()
    try:
        await running
    except BaseException as error:  # noqa: BLE001
        outcome = error
    else:
        raise AssertionError("the task finished without being cancelled")
    finally:
        blocking.release.set()
    assert recording.status == "transcribing"
    assert recording.error is None
    assert recording.transcription is None
    return outcome


async def test_cancellation_with_abort_requested_becomes_job_aborted(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome = await cancel_running(scenario, monkeypatch, abort=True)

    assert isinstance(outcome, JobAborted)
    assert isinstance(outcome.__cause__, asyncio.CancelledError)


async def test_cancellation_without_abort_is_reraised_for_retry(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome = await cancel_running(scenario, monkeypatch, abort=False)

    assert isinstance(outcome, asyncio.CancelledError)


def test_task_receives_job_context() -> None:
    assert process_recording.pass_context is True


_build_turns = task._build_turns  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001


def test_build_turns_without_words_is_empty() -> None:
    assert (
        _build_turns({"uplink": transcription([]), "downlink": transcription([])}) == []
    )


def test_build_turns_merges_consecutive_words_of_same_speaker() -> None:
    turns = _build_turns(
        {"uplink": transcription([(0.0, 0.5, " Hola"), (0.5, 1.0, " mundo")])}
    )

    assert [t.model_dump() for t in turns] == [
        {"speaker": "uplink", "start": 0.0, "end": 1.0, "text": "Hola mundo"}
    ]


def test_build_turns_alternates_speakers_in_time_order() -> None:
    turns = _build_turns(
        {
            "downlink": transcription([(1.0, 1.5, " Buenas"), (3.0, 3.5, " adiós")]),
            "uplink": transcription([(0.0, 0.5, " Hola"), (2.0, 2.5, " qué tal")]),
        }
    )

    assert [(t.speaker, t.text) for t in turns] == [
        ("uplink", "Hola"),
        ("downlink", "Buenas"),
        ("uplink", "qué tal"),
        ("downlink", "adiós"),
    ]
    assert [(t.start, t.end) for t in turns] == [
        (0.0, 0.5),
        (1.0, 1.5),
        (2.0, 2.5),
        (3.0, 3.5),
    ]


def test_build_turns_overlap_splits_turns_by_start() -> None:
    turns = _build_turns(
        {
            "uplink": transcription([(0.0, 2.0, " largo")]),
            "downlink": transcription([(1.0, 1.5, " corto")]),
        }
    )

    assert [(t.speaker, t.text) for t in turns] == [
        ("uplink", "largo"),
        ("downlink", "corto"),
    ]

import asyncio
import inspect
import threading
import time
import uuid
from pathlib import Path

import procrastinate
import pytest
from httpx import AsyncClient
from procrastinate import JobContext, testing
from procrastinate.exceptions import JobAborted

from src.recording import task
from src.recording.constants import SPEAKER
from src.recording.progress import TranscriptionProgress
from src.recording.task import process_recording
from src.shared.config import Settings
from src.shared.transcription.schema import Transcription
from tests.recording.doubles import (
    Doubles,
    FakeJobContext,
    fake_session_factory,
    make_recording,
)
from tests.recording.test_task import Transcriber

URL = "/v0/recording"


@pytest.fixture
def worker_side(monkeypatch: pytest.MonkeyPatch, doubles: Doubles) -> Transcriber:
    transcriber = Transcriber()

    def repository_factory(_session: object) -> object:
        return doubles.repository

    monkeypatch.setattr(task, "RecordingRepository", repository_factory)
    monkeypatch.setattr(task, "get_session_factory", fake_session_factory)
    monkeypatch.setattr(task, "transcribe_files", transcriber)
    return transcriber


async def run_task(context: JobContext, recording_id: str, version: int) -> None:
    await process_recording.func(context, recording_id, version)


async def queue_process_recording(
    recording_id: uuid.UUID, version: int
) -> tuple[procrastinate.App, testing.InMemoryConnector]:
    connector = testing.InMemoryConnector()
    app = procrastinate.App(connector=connector)
    retry = process_recording.retry_strategy or False
    registered = app.task(
        name="process_recording",
        queue="recording",
        retry=retry,
        pass_context=True,
    )(run_task)
    _ = await registered.defer_async(recording_id=str(recording_id), version=version)
    return app, connector


def stored_jobs(connector: testing.InMemoryConnector) -> list[dict[str, object]]:
    return [dict(job) for job in connector.jobs.values()]


async def test_queued_transcription_is_cancelled_and_never_runs(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    worker_side: Transcriber,
) -> None:
    recording = doubles.repository.add(make_recording())
    doubles.repository.open_jobs[recording.id] = [11]

    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert doubles.job_manager.cancelled == [(11, True)]
    assert recording.deleted_at is not None
    assert worker_side.calls == []
    assert [e.event for e in doubles.audit.entries].count(
        "Transcription cancelled"
    ) == 1


async def test_running_transcription_stops_at_next_checkpoint_without_saving(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    worker_side: Transcriber,
    test_settings: Settings,
) -> None:
    del test_settings
    recording = doubles.repository.add(make_recording())
    doubles.repository.open_jobs[recording.id] = [21]
    context = FakeJobContext()
    worker_side.checkpoints = 5

    def delete_while_running(index: int) -> None:
        if index == 1:
            context.aborted = True

    worker_side.on_checkpoint = delete_while_running
    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)
    assert response.status_code == 204
    assert doubles.job_manager.cancelled == [(21, True)]
    recording.deleted_at = None

    with pytest.raises(JobAborted):
        await process_recording(
            context.as_context(), str(recording.id), recording.version
        )

    assert recording.status == "transcribing"
    assert recording.status not in ("done", "failed")
    assert recording.transcription is None
    assert recording.segments is None
    assert recording.error is None
    assert recording.processed_at is None
    assert not any(e["event"] == "Processing failed" for e in recording.process_log)


async def test_done_recording_is_deleted_with_nothing_to_cancel(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording(status="done"))

    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert doubles.job_manager.cancelled == []
    assert doubles.repository.deleted == [recording.id]
    assert "Transcription cancelled" not in [e.event for e in doubles.audit.entries]
    assert recording.status == "done"


async def test_refused_cancellation_is_not_audited_but_delete_succeeds(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording())
    doubles.repository.open_jobs[recording.id] = [31]
    doubles.job_manager.refused.add(31)

    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert recording.deleted_at is not None
    assert "Transcription cancelled" not in [e.event for e in doubles.audit.entries]


async def test_reupload_with_other_audio_after_cancelling_requeues(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    test_settings: Settings,
) -> None:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    names = ("mixed", "uplink", "downlink")

    def files(suffix: bytes) -> dict[str, tuple[str, bytes, str]]:
        return {
            n: (f"{n}.m4a", f"audio-{n}".encode() + suffix, "audio/mp4") for n in names
        }

    data = {
        "date": "2026-12-20T10:00:00+00:00",
        "contact": "Juan",
        "direction": "incoming",
    }
    first = await client.post(URL, headers=auth_headers, files=files(b""), data=data)
    assert first.status_code == 201
    [recording] = doubles.repository.created
    doubles.repository.open_jobs[recording.id] = [41]
    deleted = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert doubles.job_manager.cancelled == [(41, True)]
    assert recording.deleted_at is not None

    again = await client.post(URL, headers=auth_headers, files=files(b"-v2"), data=data)

    assert again.status_code == 201
    assert recording.deleted_at is None
    assert recording.version == 2
    assert [d["version"] for d in doubles.job.deferred] == [1, 2]


def test_queued_job_kwargs_stay_compatible_with_context_signature() -> None:
    signature = inspect.signature(process_recording.func)
    queued_kwargs: dict[str, object] = {"recording_id": str(uuid.uuid4()), "version": 3}
    context = FakeJobContext().as_context()

    bound = signature.bind(context, **queued_kwargs)

    assert process_recording.pass_context is True
    assert list(signature.parameters)[0] == "context"
    assert set(queued_kwargs) == set(signature.parameters) - {"context"}
    assert bound.arguments["version"] == 3


async def test_queued_job_with_old_kwargs_runs_through_worker(
    worker_side: Transcriber, doubles: Doubles, test_settings: Settings
) -> None:
    del test_settings
    recording = doubles.repository.add(make_recording())
    app, connector = await queue_process_recording(recording.id, recording.version)

    async with app.open_async():
        await app.run_worker_async(wait=False)

    [job] = stored_jobs(connector)
    assert job["status"] == "succeeded"
    assert recording.status == "done"
    assert len(worker_side.calls) == 1


class BlockingTranscriber:
    def __init__(self) -> None:
        self.started: threading.Event = threading.Event()
        self.stopped: threading.Event = threading.Event()

    def __call__(
        self,
        _language_source: Path,
        _channels: dict[SPEAKER, Path],
        progress: TranscriptionProgress,
    ) -> tuple[str, dict[SPEAKER, Transcription]]:
        self.started.set()
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                progress.advance(0.0, 1.0)
                time.sleep(0.01)
        finally:
            self.stopped.set()
        raise AssertionError("never aborted")


async def test_abort_requested_through_real_worker_leaves_recording_untouched(
    monkeypatch: pytest.MonkeyPatch, doubles: Doubles, test_settings: Settings
) -> None:
    monkeypatch.setattr(test_settings, "progress_interval_seconds", 0.01)
    blocking = BlockingTranscriber()
    monkeypatch.setattr(task, "transcribe_files", blocking)

    def repository_factory(_session: object) -> object:
        return doubles.repository

    monkeypatch.setattr(task, "RecordingRepository", repository_factory)
    monkeypatch.setattr(task, "get_session_factory", fake_session_factory)
    recording = doubles.repository.add(make_recording())
    app, connector = await queue_process_recording(recording.id, recording.version)

    async def delete_when_running() -> None:
        while not blocking.started.is_set():
            await asyncio.sleep(0.01)
        recording.deleted_at = recording.updated_at
        _ = await app.job_manager.cancel_job_by_id_async(1, abort=True)

    async with app.open_async():
        _ = await asyncio.gather(
            app.run_worker_async(wait=False, abort_job_polling_interval=0.05),
            delete_when_running(),
        )

    assert blocking.stopped.wait(timeout=5)
    assert recording.status == "transcribing"
    assert recording.transcription is None
    assert recording.error is None
    assert not any(e["event"] == "Processing failed" for e in recording.process_log)
    [job] = stored_jobs(connector)
    assert job["status"] == "aborted"
    assert job["attempts"] == 1


async def test_worker_shutdown_without_abort_request_does_not_mark_failed(
    monkeypatch: pytest.MonkeyPatch, doubles: Doubles, test_settings: Settings
) -> None:
    monkeypatch.setattr(test_settings, "progress_interval_seconds", 0.01)
    blocking = BlockingTranscriber()
    monkeypatch.setattr(task, "transcribe_files", blocking)

    def repository_factory(_session: object) -> object:
        return doubles.repository

    monkeypatch.setattr(task, "RecordingRepository", repository_factory)
    monkeypatch.setattr(task, "get_session_factory", fake_session_factory)
    recording = doubles.repository.add(make_recording())
    app, _ = await queue_process_recording(recording.id, recording.version)
    worker = app._worker(  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
        wait=True, shutdown_graceful_timeout=0.1, install_signal_handlers=False
    )

    async def stop_when_running() -> None:
        while not blocking.started.is_set():
            await asyncio.sleep(0.01)
        worker.stop()

    async with app.open_async():
        _ = await asyncio.wait_for(
            asyncio.gather(worker.run(), stop_when_running()), timeout=10
        )

    assert blocking.stopped.wait(timeout=5)
    assert recording.status == "transcribing"
    assert recording.error is None
    assert recording.transcription is None
    assert not any(e["event"] == "Processing failed" for e in recording.process_log)

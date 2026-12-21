import datetime
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast

from procrastinate import JobContext

from src.recording.constants import DELETED_FILTER
from src.recording.model import Recording
from src.recording.schema.update import RecordingUpdate
from src.shared.audit_request.model import AuditRequest, LogEntry


def make_recording(**overrides: object) -> Recording:
    recording = Recording(
        folder="2026-12-20T10:00:00+00:00-Juan-incoming",
        date=datetime.datetime(2026, 12, 20, 10, tzinfo=datetime.UTC),
        contact="Juan",
        direction="incoming",
        audio_format=".m4a",
        mixed_sha256="a",
        uplink_sha256="b",
        downlink_sha256="c",
        updated_at=datetime.datetime(2026, 12, 20, 10, tzinfo=datetime.UTC),
    )
    for name, value in overrides.items():
        setattr(recording, name, value)
    return recording


class FakeRepository:
    def __init__(self, *_: object) -> None:
        self.store: dict[str, Recording] = {}
        self.created: list[Recording] = []
        self.updates: list[tuple[uuid.UUID, dict[str, object]]] = []
        self.deleted: list[uuid.UUID] = []
        self.open_jobs: dict[uuid.UUID, list[int]] = {}
        self.purged: list[uuid.UUID] = []
        self.calls: list[str] = []
        self.on_lock_folder: Callable[[str], None] | None = None
        self.on_lock: Callable[[Recording], None] | None = None
        self.purge_error: Exception | None = None

    def add(self, recording: Recording) -> Recording:
        if getattr(recording, "id", None) is None:
            recording.id = uuid.uuid4()
        self.store[recording.folder] = recording
        return recording

    async def get(self, recording_id: uuid.UUID) -> Recording | None:
        return next((r for r in self.store.values() if r.id == recording_id), None)

    async def get_active(self, recording_id: uuid.UUID) -> Recording | None:
        recording = await self.get(recording_id)
        return recording if recording and recording.deleted_at is None else None

    async def find(
        self,
        *,
        updated_since: datetime.datetime | None,
        deleted: DELETED_FILTER,
        limit: int,
        offset: int,
    ) -> list[Recording]:
        found = list(self.store.values())
        if updated_since is not None:
            found = [r for r in found if r.updated_at > updated_since]
        if deleted == "exclude":
            found = [r for r in found if r.deleted_at is None]
        elif deleted == "only":
            found = [r for r in found if r.deleted_at is not None]
        found.sort(key=lambda r: (r.updated_at, r.id))
        return found[offset : offset + limit]

    async def get_by_folder(self, folder: str) -> Recording | None:
        return self.store.get(folder)

    async def lock_by_folder(self, folder: str) -> Recording | None:
        self.calls.append("lock_by_folder")
        if self.on_lock_folder is not None:
            self.on_lock_folder(folder)
        return self.store.get(folder)

    async def create(self, recording: Recording, **_: object) -> Recording:
        recording.id = uuid.uuid4()
        self.store[recording.folder] = recording
        self.created.append(recording)
        return recording

    async def update(
        self, recording_id: uuid.UUID, data: RecordingUpdate, **_: object
    ) -> None:
        fields: dict[str, object] = data.model_dump(exclude_unset=True)
        self.updates.append((recording_id, fields))
        recording = await self.get(recording_id)
        if recording is not None:
            for name, value in fields.items():
                setattr(recording, name, value)

    async def set_progress(self, *_: object, **_kw: object) -> None:
        return None

    async def find_open_job_ids(self, recording_id: uuid.UUID) -> list[int]:
        return list(self.open_jobs.get(recording_id, []))

    async def soft_delete(self, recording_id: uuid.UUID, **_: object) -> None:
        self.deleted.append(recording_id)
        recording = await self.get(recording_id)
        if recording is not None:
            recording.deleted_at = datetime.datetime.now(tz=datetime.UTC)

    async def find_purgeable_ids(self, cutoff: datetime.datetime) -> list[uuid.UUID]:
        return [
            r.id
            for r in self.store.values()
            if r.deleted_at is not None and r.deleted_at < cutoff
        ]

    async def lock_purgeable(
        self, recording_id: uuid.UUID, cutoff: datetime.datetime
    ) -> Recording | None:
        recording = await self.get(recording_id)
        if recording is not None and self.on_lock is not None:
            self.on_lock(recording)
        if (
            recording is None
            or recording.deleted_at is None
            or recording.deleted_at >= cutoff
        ):
            return None
        return recording

    async def purge(self, recording: Recording, **_: object) -> None:
        if self.purge_error is not None:
            raise self.purge_error
        self.purged.append(recording.id)
        del self.store[recording.folder]


class FakeJob:
    def __init__(self) -> None:
        self.deferred: list[dict[str, object]] = []
        self.configured: list[dict[str, object]] = []

    def configure(self, **kwargs: object) -> "FakeJob":
        self.configured.append(kwargs)
        return self

    async def defer_async(self, **kwargs: object) -> int:
        self.deferred.append(kwargs)
        return 1


class FakeJobManager:
    def __init__(self) -> None:
        self.cancelled: list[tuple[int, bool]] = []
        self.refused: set[int] = set()

    async def cancel_job_by_id_async(self, job_id: int, abort: bool = False) -> bool:
        if job_id in self.refused:
            return False
        self.cancelled.append((job_id, abort))
        return True


class FakeJobContext:
    def __init__(self, abort_after_checks: int | None = None) -> None:
        self.abort_after_checks: int | None = abort_after_checks
        self.checks: int = 0
        self.aborted: bool = False

    def as_context(self) -> JobContext:
        return cast(JobContext, cast(object, self))

    def should_abort(self) -> bool:
        self.checks += 1
        if (
            self.abort_after_checks is not None
            and self.checks > self.abort_after_checks
        ):
            self.aborted = True
        return self.aborted


class AuditStore:
    def __init__(self) -> None:
        self.requests: list[AuditRequest] = []
        self.entries: list[LogEntry] = []


class FakeAuditRepository:
    def __init__(self, store: AuditStore) -> None:
        self.store: AuditStore = store

    async def create(self, audit_request: AuditRequest) -> AuditRequest:
        self.store.requests.append(audit_request)
        return audit_request

    async def update(self, *_: object, **_kw: object) -> None:
        return None

    async def add_log(self, _audit_request_id: uuid.UUID, entry: LogEntry) -> None:
        self.store.entries.append(entry)


@asynccontextmanager
async def fake_session_scope() -> AsyncGenerator[object]:
    yield SimpleNamespace()


def fake_session_factory() -> object:
    return lambda: fake_session_scope()


@dataclass
class Doubles:
    repository: FakeRepository = field(default_factory=FakeRepository)
    job: FakeJob = field(default_factory=FakeJob)
    job_manager: FakeJobManager = field(default_factory=FakeJobManager)
    audit: AuditStore = field(default_factory=AuditStore)

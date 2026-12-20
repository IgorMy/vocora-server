import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from src.main import app
from src.recording.model import Recording
from src.recording.services import upload_recording
from src.shared.audit_request import log as audit_log_module
from src.shared.audit_request import middleware as audit_middleware
from src.shared.audit_request.model import AuditRequest, LogEntry
from src.shared.config import Settings
from src.shared.database.engine import get_session

CONTACT = "Juan Pérez"
AUDIT_LOGGER = "src.shared.audit_request.log"


class AuditStore:
    requests: list[AuditRequest] = []
    entries: list[LogEntry] = []


class FakeAuditRepository:
    def __init__(self, _session: object) -> None:
        pass

    async def create(self, audit_request: AuditRequest) -> AuditRequest:
        AuditStore.requests.append(audit_request)
        return audit_request

    async def update(self, *_: object, **_kw: object) -> None:
        return None

    async def add_log(self, _audit_request_id: uuid.UUID, entry: LogEntry) -> None:
        AuditStore.entries.append(entry)


class FakeRepository:
    store: dict[str, Recording] = {}

    def __init__(self, _session: object) -> None:
        pass

    async def get_by_folder(self, folder: str) -> Recording | None:
        return self.store.get(folder)

    async def create(self, recording: Recording, **_: object) -> Recording:
        recording.id = uuid.uuid4()
        self.store[recording.folder] = recording
        return recording

    async def update(self, *_: object, **_kw: object) -> None:
        return None


class FakeJob:
    def configure(self, **_: object) -> "FakeJob":
        return self

    async def defer_async(self, **_: object) -> int:
        return 1


@asynccontextmanager
async def fake_session_scope() -> AsyncGenerator[object]:
    yield SimpleNamespace()


def fake_session_factory() -> object:
    return lambda: fake_session_scope()


@pytest.fixture(autouse=True)
def doubles(monkeypatch: pytest.MonkeyPatch, test_settings: Settings) -> Iterator[None]:
    FakeRepository.store = {}
    AuditStore.requests = []
    AuditStore.entries = []
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)

    async def fake_session() -> AsyncIterator[object]:
        yield SimpleNamespace()

    app.dependency_overrides[get_session] = fake_session
    monkeypatch.setattr(upload_recording, "RecordingRepository", FakeRepository)
    monkeypatch.setattr(upload_recording, "process_recording", FakeJob())
    monkeypatch.setattr(audit_log_module, "AuditRequestRepository", FakeAuditRepository)
    monkeypatch.setattr(audit_log_module, "get_session_factory", fake_session_factory)
    monkeypatch.setattr(audit_middleware, "AuditRequestRepository", FakeAuditRepository)
    monkeypatch.setattr(audit_middleware, "get_session_factory", fake_session_factory)
    yield
    app.dependency_overrides.clear()


async def upload(
    client: AsyncClient,
    headers: dict[str, str],
    contact: str = CONTACT,
    date: str = "2026-12-20T11:00:00+01:00",
    direction: str = "incoming",
):
    files = {
        name: (f"{name}.m4a", f"audio-{name}".encode(), "audio/mp4")
        for name in ("mixed", "uplink", "downlink")
    }
    return await client.post(
        "/v0/recording",
        headers=headers,
        files=files,
        data={"contact": contact, "date": date, "direction": direction},
    )


def audit_texts() -> list[str]:
    return [entry.model_dump_json() for entry in AuditStore.entries]


def log_texts(caplog: pytest.LogCaptureFixture, start: int = 0) -> list[str]:
    return [
        record.getMessage() + " " + str(record.__dict__)
        for record in caplog.records[start:]
    ]


def event(name: str) -> LogEntry:
    matches = [e for e in AuditStore.entries if e.event == name]
    assert len(matches) == 1
    return matches[0]


async def test_received_event_has_date_direction_and_sizes(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await upload(client, auth_headers)

    assert response.status_code == 201
    extra = event("Recording received").extra
    assert extra is not None
    assert extra == {
        "date": "2026-12-20T10:00:00+00:00",
        "direction": "incoming",
        "sizes": {
            "mixed": len(b"audio-mixed"),
            "uplink": len(b"audio-uplink"),
            "downlink": len(b"audio-downlink"),
        },
    }
    assert "folder" not in extra


async def test_no_event_of_the_upload_contains_the_contact(
    client: AsyncClient,
    auth_headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = await upload(client, auth_headers)

    assert response.status_code == 201
    assert "Recording received" in [e.event for e in AuditStore.entries]
    assert len(AuditStore.entries) >= 3
    assert any(r.name == AUDIT_LOGGER for r in caplog.records)
    for text in audit_texts() + log_texts(caplog):
        assert "Juan" not in text
        assert "Pérez" not in text
    assert "Juan" not in str(AuditStore.requests[0].query_params)


async def test_repeated_upload_does_not_log_the_contact(
    client: AsyncClient,
    auth_headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    first = await upload(client, auth_headers)
    assert first.status_code == 201
    entries_before = len(AuditStore.entries)

    with caplog.at_level(logging.DEBUG):
        second = await upload(client, auth_headers)

    assert second.status_code == 200
    second_entries = [e.model_dump_json() for e in AuditStore.entries[entries_before:]]
    assert any("already exists" in text for text in second_entries)
    assert any(r.name == AUDIT_LOGGER for r in caplog.records)
    for text in second_entries + log_texts(caplog):
        assert "Juan" not in text
        assert "Pérez" not in text

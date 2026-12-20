from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace

import pytest

from src.main import app
from src.recording.services import (
    delete_recording,
    get_recording,
    list_recording,
    upload_recording,
)
from src.shared.audit_request import log as audit_log_module
from src.shared.audit_request import middleware as audit_middleware
from src.shared.database.engine import get_session
from tests.recording.doubles import (
    Doubles,
    FakeAuditRepository,
    FakeRepository,
    fake_session_factory,
)


@pytest.fixture
def doubles(monkeypatch: pytest.MonkeyPatch) -> Iterator[Doubles]:
    doubles = Doubles()
    audit_repository = FakeAuditRepository(doubles.audit)

    async def fake_session() -> AsyncIterator[object]:
        yield SimpleNamespace()

    app.dependency_overrides[get_session] = fake_session

    def recording_repository(_session: object) -> FakeRepository:
        return doubles.repository

    def audit_request_repository(_session: object) -> FakeAuditRepository:
        return audit_repository

    for service in (upload_recording, list_recording, get_recording, delete_recording):
        monkeypatch.setattr(service, "RecordingRepository", recording_repository)
    monkeypatch.setattr(upload_recording, "process_recording", doubles.job)
    monkeypatch.setattr(
        delete_recording,
        "queue_app",
        SimpleNamespace(job_manager=doubles.job_manager),
    )
    for module in (audit_log_module, audit_middleware):
        monkeypatch.setattr(module, "AuditRequestRepository", audit_request_repository)
        monkeypatch.setattr(module, "get_session_factory", fake_session_factory)
    yield doubles
    app.dependency_overrides.clear()

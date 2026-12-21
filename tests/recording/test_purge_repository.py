import datetime
import uuid
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from src.recording.model import Recording
from src.recording.repository import RecordingRepository
from src.shared.audit_change.model import AuditChange
from tests.recording.doubles import make_recording

NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.UTC)
CUTOFF = NOW - datetime.timedelta(days=30)


class FakeResult:
    def __init__(self, values: list[uuid.UUID]) -> None:
        self.values: list[uuid.UUID] = values

    def scalars(self) -> list[uuid.UUID]:
        return self.values


class FakeSession:
    def __init__(self, record: Recording | None = None) -> None:
        self.record: Recording | None = record
        self.added: list[object] = []
        self.deleted: list[object] = []
        self.commits: int = 0
        self.rollbacks: int = 0
        self.statements: list[str] = []
        self.get_kwargs: dict[str, object] = {}
        self.ids: list[uuid.UUID] = []

    async def get(
        self, _model: object, _id: object, **kwargs: object
    ) -> Recording | None:
        self.get_kwargs = kwargs
        return self.record

    def add(self, item: object) -> None:
        self.added.append(item)

    async def delete(self, item: object) -> None:
        self.deleted.append(item)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def execute(self, statement: object) -> FakeResult:
        self.statements.append(str(statement))
        return FakeResult(self.ids)


def repository(session: FakeSession) -> RecordingRepository:
    return RecordingRepository(cast(AsyncSession, cast(object, session)))


def deleted(days: int) -> Recording:
    recording = make_recording(deleted_at=NOW - datetime.timedelta(days=days))
    recording.id = uuid.uuid4()
    return recording


async def test_lock_purgeable_locks_the_row_and_returns_it() -> None:
    recording = deleted(31)
    session = FakeSession(recording)

    found = await repository(session).lock_purgeable(recording.id, CUTOFF)

    assert found is recording
    assert session.get_kwargs == {"with_for_update": True, "populate_existing": True}
    assert session.rollbacks == 0


async def test_lock_purgeable_skips_a_reactivated_recording() -> None:
    recording = deleted(31)
    recording.deleted_at = None
    session = FakeSession(recording)

    assert await repository(session).lock_purgeable(recording.id, CUTOFF) is None
    assert session.rollbacks == 1


async def test_lock_purgeable_skips_a_recent_deletion() -> None:
    recording = deleted(29)
    session = FakeSession(recording)

    assert await repository(session).lock_purgeable(recording.id, CUTOFF) is None
    assert session.rollbacks == 1


async def test_lock_purgeable_skips_a_missing_recording() -> None:
    session = FakeSession(None)

    assert await repository(session).lock_purgeable(uuid.uuid4(), CUTOFF) is None
    assert session.rollbacks == 1


async def test_purge_deletes_and_audits_without_personal_data() -> None:
    recording = deleted(31)
    session = FakeSession(recording)

    await repository(session).purge(recording, actor="system")

    assert session.deleted == [recording]
    assert session.commits == 1
    [audit] = [item for item in session.added if isinstance(item, AuditChange)]
    assert audit.operation == "delete"
    assert audit.actor == "system"
    assert audit.table_name == "recording"
    assert audit.record_id == recording.id
    assert audit.changes == {"id": str(recording.id)}
    assert recording.contact not in str(audit.changes)
    assert recording.folder not in str(audit.changes)


async def test_find_purgeable_ids_returns_ids_of_old_deletions() -> None:
    session = FakeSession()
    session.ids = [uuid.uuid4(), uuid.uuid4()]

    found = await repository(session).find_purgeable_ids(CUTOFF)

    assert found == session.ids
    [statement] = session.statements
    assert "deleted_at IS NOT NULL" in statement
    assert "deleted_at <" in statement

import datetime
import uuid

from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import Executable

from src.recording.model import Recording
from src.recording.repository import RecordingRepository
from src.recording.schema.response import RecordingDetail, RecordingSummary


class RecordingSession:
    """Keeps the statements instead of running them."""

    def __init__(self) -> None:
        self.statements: list[Executable] = []
        self.commits: int = 0

    async def execute(self, statement: Executable) -> None:
        self.statements.append(statement)

    async def commit(self) -> None:
        self.commits += 1


def make_recording(**values: object) -> Recording:
    return Recording(
        folder="2026-12-13T12:00:00-ana-incoming",
        date=datetime.datetime(2026, 12, 13, 12, 0, tzinfo=datetime.UTC),
        contact="ana",
        direction="incoming",
        audio_format=".m4a",
        mixed_sha256="m",
        uplink_sha256="u",
        downlink_sha256="d",
        **values,  # pyright: ignore[reportArgumentType]
    )


def test_progress_in_list_and_detail() -> None:
    finish = datetime.datetime(2026, 12, 13, 12, 5, tzinfo=datetime.UTC)
    recording = make_recording(
        status="transcribing", progress=42, estimated_finish_at=finish
    )

    for schema in (RecordingSummary, RecordingDetail):
        response = schema.model_validate(recording)
        assert response.progress == 42
        assert response.estimated_finish_at == finish


def test_progress_is_empty_before_processing() -> None:
    response = RecordingSummary.model_validate(make_recording())

    assert response.progress is None
    assert response.estimated_finish_at is None


async def test_set_progress_keeps_updated_at_and_only_while_transcribing() -> None:
    session = RecordingSession()
    repository = RecordingRepository(session)  # pyright: ignore[reportArgumentType]

    await repository.set_progress(uuid.uuid4(), 3, 42, None)

    sql = str(session.statements[0].compile(dialect=postgresql.dialect()))  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownArgumentType]
    assert "updated_at=recording.updated_at" in sql
    assert "recording.version = " in sql
    assert "recording.status = " in sql
    assert session.commits == 1


def test_progress_is_not_audited() -> None:
    assert {"progress", "estimated_finish_at"} <= RecordingRepository.ignored_columns

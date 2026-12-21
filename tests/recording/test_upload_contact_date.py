import datetime
import io
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from src.recording.schema.request import UploadRecordingRequest
from src.recording.services import upload_recording
from src.shared.config import Settings
from tests.recording.doubles import FakeRepository


def make_request(
    contact: str, date: str = "2026-12-20T10:00:00Z"
) -> UploadRecordingRequest:
    def audio(name: str) -> UploadFile:
        return UploadFile(io.BytesIO(b"x"), filename=f"{name}.m4a", size=1)

    return UploadRecordingRequest.model_validate(
        {
            "mixed": audio("mixed"),
            "uplink": audio("uplink"),
            "downlink": audio("downlink"),
            "contact": contact,
            "date": date,
            "direction": "incoming",
        }
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Ana   García  ", "Ana García"),
        ("María  José", "María José"),
        ("Ana", "Ana"),
    ],
)
def test_contact_is_normalized(raw: str, expected: str) -> None:
    assert make_request(raw).contact == expected


@pytest.mark.parametrize(
    "raw", ["", "   ", "a/b", "a\\b", "..", "a..b", "../x", "  /  "]
)
def test_contact_is_rejected(raw: str) -> None:
    with pytest.raises(ValidationError) as info:
        _ = make_request(raw)
    assert "contact" in str(info.value)


def test_date_with_zone_is_converted_to_utc() -> None:
    result = make_request("Ana", "2026-12-20T12:00:00+02:00").date
    assert result == datetime.datetime(2026, 12, 20, 10, 0, tzinfo=datetime.UTC)
    assert result.utcoffset() == datetime.timedelta(0)


def test_date_without_zone_is_assigned_utc() -> None:
    result = make_request("Ana", "2026-12-20T12:00:00").date
    assert result == datetime.datetime(2026, 12, 20, 12, 0, tzinfo=datetime.UTC)


async def test_service_rejects_folder_outside_recordings_dir(
    test_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = test_settings.recordings_dir
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    request = make_request("Ana")
    folder_name = f"{request.date.isoformat()}-Ana-{request.direction}"
    (root / folder_name).symlink_to(outside, target_is_directory=True)

    class Boom:
        def __init__(self, *_: object) -> None:
            raise AssertionError("repository must not be touched")

    monkeypatch.setattr(upload_recording, "RecordingRepository", Boom)

    with pytest.raises(HTTPException) as info:
        _ = await upload_recording.upload_recording_service(request, None)  # pyright: ignore[reportArgumentType]

    assert info.value.status_code == 422
    assert list(outside.iterdir()) == []


async def test_received_event_logs_date_direction_and_sizes_without_contact(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_settings.recordings_dir.mkdir()
    request = make_request("Ana García", "2026-12-20T12:00:00+02:00")
    events: list[tuple[str, str, dict[str, object] | None]] = []

    class Stop(Exception):
        pass

    async def fake_audit_log(
        level: str, message: str, data: dict[str, object] | None = None
    ) -> None:
        events.append((level, message, data))
        raise Stop

    monkeypatch.setattr(upload_recording, "audit_log", fake_audit_log)
    repository = FakeRepository()

    def fake_repository(_session: object) -> FakeRepository:
        return repository

    monkeypatch.setattr(upload_recording, "RecordingRepository", fake_repository)

    with pytest.raises(Stop):
        _ = await upload_recording.upload_recording_service(request, None)  # pyright: ignore[reportArgumentType]

    assert events == [
        (
            "INFO",
            "Recording received",
            {
                "date": "2026-12-20T10:00:00+00:00",
                "direction": "incoming",
                "sizes": {"mixed": 1, "uplink": 1, "downlink": 1},
            },
        )
    ]
    assert "Ana" not in str(events)

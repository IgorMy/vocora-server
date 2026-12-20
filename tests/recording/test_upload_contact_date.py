import datetime
import io
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from src.recording.schema.request import UploadRecordingRequest
from src.recording.services import upload_recording
from src.shared.config import Settings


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

import io

import pytest
from fastapi import UploadFile
from pydantic import ValidationError

from src.recording.schema.request import UploadRecordingRequest


def make_request(contact: str) -> UploadRecordingRequest:
    def audio(name: str) -> UploadFile:
        return UploadFile(io.BytesIO(b"x"), filename=f"{name}.m4a", size=1)

    return UploadRecordingRequest.model_validate(
        {
            "mixed": audio("mixed"),
            "uplink": audio("uplink"),
            "downlink": audio("downlink"),
            "contact": contact,
            "date": "2026-12-20T10:00:00Z",
            "direction": "incoming",
        }
    )


@pytest.mark.parametrize(
    "contact", ["Juan\x00Perez", "Juan\x07", "\x1bJuan", "Juan\x7f", "Juan\x9b"]
)
def test_contact_rejects_control_characters(contact: str) -> None:
    with pytest.raises(ValidationError) as exc:
        _ = make_request(contact)
    assert "contact: contains control characters" in str(exc.value)


def test_contact_accepts_whitespace_controls_as_space() -> None:
    assert make_request("Juan\tPérez\n").contact == "Juan Pérez"


def test_contact_accepts_unicode_text() -> None:
    assert make_request("María José 😀").contact == "María José 😀"

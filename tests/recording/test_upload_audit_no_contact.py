import logging

import pytest
from httpx import AsyncClient

from src.shared.audit_request.model import LogEntry
from src.shared.config import Settings
from tests.recording.doubles import AuditStore, Doubles

pytestmark = pytest.mark.usefixtures("doubles")


CONTACT = "Juan Pérez"
AUDIT_LOGGER = "src.shared.audit_request.log"


@pytest.fixture(autouse=True)
def recordings_root(test_settings: Settings) -> None:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)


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


def audit_texts(store: AuditStore) -> list[str]:
    return [entry.model_dump_json() for entry in store.entries]


def log_texts(caplog: pytest.LogCaptureFixture, start: int = 0) -> list[str]:
    return [
        record.getMessage() + " " + str(record.__dict__)
        for record in caplog.records[start:]
    ]


def event(store: AuditStore, name: str) -> LogEntry:
    matches = [e for e in store.entries if e.event == name]
    assert len(matches) == 1
    return matches[0]


async def test_received_event_has_date_direction_and_sizes(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    response = await upload(client, auth_headers)

    assert response.status_code == 201
    extra = event(doubles.audit, "Recording received").extra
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
    doubles: Doubles,
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = await upload(client, auth_headers)

    assert response.status_code == 201
    assert "Recording received" in [e.event for e in doubles.audit.entries]
    assert len(doubles.audit.entries) >= 3
    assert any(r.name == AUDIT_LOGGER for r in caplog.records)
    for text in audit_texts(doubles.audit) + log_texts(caplog):
        assert "Juan" not in text
        assert "Pérez" not in text
    assert "Juan" not in str(doubles.audit.requests[0].query_params)


async def test_repeated_upload_does_not_log_the_contact(
    client: AsyncClient,
    auth_headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
    doubles: Doubles,
) -> None:
    first = await upload(client, auth_headers)
    assert first.status_code == 201
    entries_before = len(doubles.audit.entries)

    with caplog.at_level(logging.DEBUG):
        second = await upload(client, auth_headers)

    assert second.status_code == 200
    second_entries = [
        e.model_dump_json() for e in doubles.audit.entries[entries_before:]
    ]
    assert any("already exists" in text for text in second_entries)
    assert any(r.name == AUDIT_LOGGER for r in caplog.records)
    for text in second_entries + log_texts(caplog):
        assert "Juan" not in text
        assert "Pérez" not in text

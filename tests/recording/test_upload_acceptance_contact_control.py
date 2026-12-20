import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from httpx import AsyncClient, Response

from src.main import app
from src.recording.model import Recording
from src.recording.services import upload_recording
from src.shared.config import Settings
from src.shared.database.engine import get_session


class FakeRepository:
    store: dict[str, Recording] = {}
    created: list[Recording] = []

    def __init__(self, _session: object) -> None:
        pass

    async def get_by_folder(self, folder: str) -> Recording | None:
        return self.store.get(folder)

    async def create(self, recording: Recording, **_: object) -> Recording:
        recording.id = uuid.uuid4()
        self.store[recording.folder] = recording
        self.created.append(recording)
        return recording

    async def update(self, *_: object, **_kw: object) -> None:
        return None


class FakeJob:
    deferred: list[dict[str, object]] = []

    def configure(self, **_: object) -> "FakeJob":
        return self

    async def defer_async(self, **kwargs: object) -> int:
        self.deferred.append(kwargs)
        return 1


@pytest.fixture(autouse=True)
def doubles(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    FakeRepository.store = {}
    FakeRepository.created = []
    FakeJob.deferred = []

    async def fake_session() -> AsyncIterator[object]:
        yield SimpleNamespace()

    app.dependency_overrides[get_session] = fake_session
    monkeypatch.setattr(upload_recording, "RecordingRepository", FakeRepository)
    monkeypatch.setattr(upload_recording, "process_recording", FakeJob())
    yield
    app.dependency_overrides.clear()


async def upload(
    client: AsyncClient, headers: dict[str, str], contact: str
) -> Response:
    files = {
        name: (f"{name}.m4a", f"audio-{name}".encode(), "audio/mp4")
        for name in ("mixed", "uplink", "downlink")
    }
    return await client.post(
        "/v0/recording",
        headers=headers,
        files=files,
        data={
            "contact": contact,
            "date": "2026-12-20T10:00:00+00:00",
            "direction": "incoming",
        },
    )


@pytest.mark.parametrize(
    "contact",
    [
        "Juan\x00Pérez",
        "Juan\x07",
        "\x1bJuan",
        "Juan\x7f",
        "Juan\x9bPérez",
    ],
    ids=["nulo", "campana", "escape", "del", "c1-csi"],
)
async def test_rejects_contact_with_control_character(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    contact: str,
) -> None:
    root = test_settings.recordings_dir
    root.mkdir(parents=True, exist_ok=True)

    response = await upload(client, auth_headers, contact)

    assert response.status_code == 422
    detail = cast("list[dict[str, object]]", response.json()["detail"])
    assert [item["loc"] for item in detail] == [["body", "contact"]]
    message = cast("str", detail[0]["msg"])
    assert "contact: contains control characters" in message
    assert "Juan" not in message
    assert list(root.parent.rglob("*.m4a")) == []
    assert list(root.iterdir()) == []
    assert FakeRepository.created == []
    assert FakeRepository.store == {}
    assert FakeJob.deferred == []


async def test_whitespace_controls_are_normalized(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root: Path = test_settings.recordings_dir
    root.mkdir(parents=True, exist_ok=True)

    response = await upload(client, auth_headers, "Juan\tPérez\n")

    assert response.status_code == 201
    assert [r.contact for r in FakeRepository.created] == ["Juan Pérez"]
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-Juan Pérez-incoming"
    ]
    assert len(FakeJob.deferred) == 1


async def test_accepts_contact_without_control_characters(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root: Path = test_settings.recordings_dir
    root.mkdir(parents=True, exist_ok=True)

    response = await upload(client, auth_headers, "María José 😀")

    assert response.status_code == 201
    assert [r.contact for r in FakeRepository.created] == ["María José 😀"]
    assert len(list(root.iterdir())) == 1
    assert len(FakeJob.deferred) == 1

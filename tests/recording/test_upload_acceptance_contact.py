import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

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


def audios() -> dict[str, tuple[str, bytes, str]]:
    return {
        name: (f"{name}.m4a", f"audio-{name}".encode(), "audio/mp4")
        for name in ("mixed", "uplink", "downlink")
    }


async def upload(
    client: AsyncClient,
    headers: dict[str, str],
    contact: str,
    date: str = "2026-12-20T10:00:00+00:00",
    direction: str = "incoming",
):
    return await client.post(
        "/v0/recording",
        headers=headers,
        files=audios(),
        data={"contact": contact, "date": date, "direction": direction},
    )


def recordings_dir(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


def assert_rejected(body: str, status: int, root: Path) -> None:
    assert status == 422
    assert "contact" in body
    assert list(root.parent.rglob("*.m4a")) == []
    assert list(root.iterdir()) == []
    assert FakeRepository.created == []
    assert FakeRepository.store == {}
    assert FakeJob.deferred == []


@pytest.mark.parametrize(
    "contact",
    ["Juan / trabajo", "a\\b", "..", "a-incoming/../../x"],
)
async def test_rejects_contact_that_alters_path(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    contact: str,
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, contact)
    assert_rejected(response.text, response.status_code, root)


async def test_rejects_contact_empty_after_normalizing(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, "   ")
    assert_rejected(response.text, response.status_code, root)


async def test_contact_is_normalized(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, "  Juan    Pérez ")
    assert response.status_code == 201
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-Juan Pérez-incoming"
    ]
    assert [r.contact for r in FakeRepository.created] == ["Juan Pérez"]
    assert len(FakeJob.deferred) == 1


async def test_date_is_converted_to_utc(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(
        client, auth_headers, "600000000", "2026-12-20T11:00:00+01:00", "outgoing"
    )
    assert response.status_code == 201
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-600000000-outgoing"
    ]


async def test_date_without_zone_is_utc(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(
        client, auth_headers, "600000000", "2026-12-20T10:00:00", "call"
    )
    assert response.status_code == 201
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-600000000-call"
    ]


async def test_same_call_with_other_format_is_same_call(
    client: AsyncClient, auth_headers: dict[str, str], test_settings: Settings
) -> None:
    root = recordings_dir(test_settings)
    first = await upload(client, auth_headers, "Juan Pérez")
    second = await upload(
        client, auth_headers, " Juan  Pérez", "2026-12-20T11:00:00+01:00"
    )
    assert first.status_code == 201
    assert second.status_code == 200
    assert len(FakeRepository.created) == 1
    assert len(list(root.iterdir())) == 1
    assert len(FakeJob.deferred) == 1


async def test_folder_outside_recordings_dir_fails_without_writing(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    root = recordings_dir(test_settings)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "2026-12-20T10:00:00+00:00-Juan-incoming").symlink_to(
        outside, target_is_directory=True
    )
    response = await upload(client, auth_headers, "Juan")
    assert response.status_code == 422
    assert "contact" in response.text
    assert list(outside.iterdir()) == []
    assert FakeRepository.created == []
    assert FakeJob.deferred == []

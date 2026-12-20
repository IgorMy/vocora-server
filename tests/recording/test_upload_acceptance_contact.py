from pathlib import Path

import pytest
from httpx import AsyncClient

from src.shared.config import Settings
from tests.recording.doubles import Doubles

pytestmark = pytest.mark.usefixtures("doubles")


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


def assert_rejected(body: str, status: int, root: Path, doubles: Doubles) -> None:
    assert status == 422
    assert "contact" in body
    assert list(root.parent.rglob("*.m4a")) == []
    assert list(root.iterdir()) == []
    assert doubles.repository.created == []
    assert doubles.repository.store == {}
    assert doubles.job.deferred == []


@pytest.mark.parametrize(
    "contact",
    ["Juan / trabajo", "a\\b", "..", "a-incoming/../../x"],
)
async def test_rejects_contact_that_alters_path(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    contact: str,
    doubles: Doubles,
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, contact)
    assert_rejected(response.text, response.status_code, root, doubles)


async def test_rejects_contact_empty_after_normalizing(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    doubles: Doubles,
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, "   ")
    assert_rejected(response.text, response.status_code, root, doubles)


async def test_contact_is_normalized(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    doubles: Doubles,
) -> None:
    root = recordings_dir(test_settings)
    response = await upload(client, auth_headers, "  Juan    Pérez ")
    assert response.status_code == 201
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-Juan Pérez-incoming"
    ]
    assert [r.contact for r in doubles.repository.created] == ["Juan Pérez"]
    assert len(doubles.job.deferred) == 1


async def test_date_is_converted_to_utc(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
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
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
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
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    doubles: Doubles,
) -> None:
    root = recordings_dir(test_settings)
    first = await upload(client, auth_headers, "Juan Pérez")
    second = await upload(
        client, auth_headers, " Juan  Pérez", "2026-12-20T11:00:00+01:00"
    )
    assert first.status_code == 201
    assert second.status_code == 200
    assert len(doubles.repository.created) == 1
    assert len(list(root.iterdir())) == 1
    assert len(doubles.job.deferred) == 1


async def test_folder_outside_recordings_dir_fails_without_writing(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    tmp_path: Path,
    doubles: Doubles,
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
    assert doubles.repository.created == []
    assert doubles.job.deferred == []

from pathlib import Path
from typing import cast

import pytest
from httpx import AsyncClient, Response

from src.shared.config import Settings
from tests.recording.doubles import Doubles

pytestmark = pytest.mark.usefixtures("doubles")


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
    doubles: Doubles,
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
    assert doubles.repository.created == []
    assert doubles.repository.store == {}
    assert doubles.job.deferred == []


async def test_whitespace_controls_are_normalized(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    doubles: Doubles,
) -> None:
    root: Path = test_settings.recordings_dir
    root.mkdir(parents=True, exist_ok=True)

    response = await upload(client, auth_headers, "Juan\tPérez\n")

    assert response.status_code == 201
    assert [r.contact for r in doubles.repository.created] == ["Juan Pérez"]
    assert [p.name for p in root.iterdir()] == [
        "2026-12-20T10:00:00+00:00-Juan Pérez-incoming"
    ]
    assert len(doubles.job.deferred) == 1


async def test_accepts_contact_without_control_characters(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    doubles: Doubles,
) -> None:
    root: Path = test_settings.recordings_dir
    root.mkdir(parents=True, exist_ok=True)

    response = await upload(client, auth_headers, "María José 😀")

    assert response.status_code == 201
    assert [r.contact for r in doubles.repository.created] == ["María José 😀"]
    assert len(list(root.iterdir())) == 1
    assert len(doubles.job.deferred) == 1

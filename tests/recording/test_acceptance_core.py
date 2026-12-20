import datetime
import hashlib
import uuid
from pathlib import Path
from typing import cast

import pytest
from httpx import AsyncClient, Response

from src.recording import constants
from src.recording.schema import request as request_schema
from src.shared.config import Settings
from tests.recording.doubles import Doubles, make_recording

URL = "/v0/recording"
DATA = {
    "contact": "Juan",
    "date": "2026-12-20T10:00:00+00:00",
    "direction": "incoming",
}
FOLDER = "2026-12-20T10:00:00+00:00-Juan-incoming"
NAMES = ("mixed", "uplink", "downlink")


def audios(
    suffix: bytes = b"", overrides: dict[str, tuple[str, bytes, str]] | None = None
) -> dict[str, tuple[str, bytes, str]]:
    files = {
        name: (f"{name}.m4a", f"audio-{name}".encode() + suffix, "audio/mp4")
        for name in NAMES
    }
    files.update(overrides or {})
    return files


async def upload(
    client: AsyncClient,
    headers: dict[str, str],
    files: dict[str, tuple[str, bytes, str]] | None = None,
):
    return await client.post(URL, headers=headers, files=files or audios(), data=DATA)


@pytest.fixture
def root(test_settings: Settings) -> Path:
    test_settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.recordings_dir


# --- Escenario: sin token ---


async def test_without_token_all_endpoints_return_401(
    client: AsyncClient, doubles: Doubles
) -> None:
    some_id = uuid.uuid4()
    responses = [
        await client.post(URL, files=audios(), data=DATA),
        await client.get(URL),
        await client.get(f"{URL}/{some_id}"),
        await client.delete(f"{URL}/{some_id}"),
    ]
    assert [r.status_code for r in responses] == [401, 401, 401, 401]
    assert doubles.repository.created == []
    assert doubles.job.deferred == []


# --- Escenario: subida nueva ---


async def test_new_upload_writes_audios_creates_record_and_queues(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    response = await upload(client, auth_headers)

    assert response.status_code == 201
    for name in NAMES:
        assert (root / FOLDER / f"{name}.m4a").read_bytes() == f"audio-{name}".encode()
    [recording] = doubles.repository.created
    assert recording.folder == FOLDER
    assert recording.audio_format == ".m4a"
    assert recording.mixed_sha256 == hashlib.sha256(b"audio-mixed").hexdigest()
    assert recording.uplink_sha256 == hashlib.sha256(b"audio-uplink").hexdigest()
    assert recording.downlink_sha256 == hashlib.sha256(b"audio-downlink").hexdigest()
    assert doubles.job.deferred == [{"recording_id": str(recording.id), "version": 1}]


async def test_new_upload_locks_job_by_recording_id(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configured: list[dict[str, object]] = []
    original = doubles.job.configure

    def configure(**kwargs: object):
        configured.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(doubles.job, "configure", configure)

    response = await upload(client, auth_headers)

    assert response.status_code == 201
    [recording] = doubles.repository.created
    assert configured == [{"lock": str(recording.id)}]
    assert root.exists()


# --- Escenario: subida repetida ---


async def test_repeated_upload_same_content_returns_200_and_does_nothing(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    first = await upload(client, auth_headers)
    second = await upload(client, auth_headers)

    assert (first.status_code, second.status_code) == (201, 200)
    assert len(doubles.repository.created) == 1
    assert doubles.repository.updates == []
    assert len(doubles.job.deferred) == 1
    assert (root / FOLDER / "mixed.m4a").exists()


# --- Escenario: contenido distinto ---


async def test_upload_with_different_content_overwrites_and_bumps_version(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers)
    response = await upload(client, auth_headers, audios(b"-v2"))

    assert response.status_code == 201
    [recording] = doubles.repository.created
    assert (root / FOLDER / "mixed.m4a").read_bytes() == b"audio-mixed-v2"
    assert recording.version == 2
    assert recording.status == "pending"
    assert recording.mixed_sha256 == hashlib.sha256(b"audio-mixed-v2").hexdigest()
    assert [d["version"] for d in doubles.job.deferred] == [1, 2]
    assert len(doubles.repository.created) == 1


async def test_upload_with_different_content_reactivates_deleted_recording(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
) -> None:
    _ = await upload(client, auth_headers)
    [recording] = doubles.repository.created
    deleted = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert recording.deleted_at is not None

    response = await upload(client, auth_headers, audios(b"-v2"))

    assert response.status_code == 201
    assert recording.deleted_at is None
    assert recording.version == 2
    assert len(doubles.job.deferred) == 2
    assert root.exists()


# --- Escenario: audio inválido ---


@pytest.mark.parametrize(
    ("field", "filename"),
    [("mixed", "mixed.wav"), ("downlink", "downlink.txt")],
)
async def test_invalid_extension_returns_422_with_field(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    field: str,
    filename: str,
) -> None:
    response = await upload(
        client, auth_headers, audios(overrides={field: (filename, b"x", "audio/x")})
    )

    assert response.status_code == 422
    assert f"{field}: Invalid file extension" in response.text
    assert list(root.iterdir()) == []
    assert doubles.repository.created == []
    assert doubles.job.deferred == []


async def test_oversized_audio_returns_422_with_field(
    client: AsyncClient,
    auth_headers: dict[str, str],
    root: Path,
    doubles: Doubles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # El límite real es 100 MB: se reduce a 10 bytes para no reservar memoria.
    monkeypatch.setattr(request_schema, "MAX_AUDIO_FILE_SIZE", 10, raising=True)

    response = await upload(
        client,
        auth_headers,
        audios(overrides={"uplink": ("uplink.m4a", b"x" * 11, "audio/mp4")}),
    )

    assert response.status_code == 422
    assert "uplink: File is too large" in response.text
    assert list(root.iterdir()) == []
    assert doubles.repository.created == []
    assert doubles.job.deferred == []


def test_audio_size_limit_is_100_mb() -> None:
    assert constants.MAX_AUDIO_FILE_SIZE == 100 * 1024 * 1024


# --- Escenario: lista ---


def seed(doubles: Doubles) -> dict[str, uuid.UUID]:
    base = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    ids: dict[str, uuid.UUID] = {}
    for index, name in enumerate(("a", "b", "c", "d")):
        recording = make_recording(
            folder=f"folder-{name}",
            contact=name,
            updated_at=base + datetime.timedelta(days=index),
            deleted_at=base if name in ("b", "d") else None,
        )
        ids[name] = doubles.repository.add(recording).id
    return ids


def page(response: Response) -> dict[str, object]:
    return cast("dict[str, object]", response.json())


def contacts(response: Response) -> list[str]:
    items = cast("list[dict[str, str]]", page(response)["items"])
    return [item["contact"] for item in items]


async def test_list_excludes_deleted_by_default(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    _ = seed(doubles)
    response = await client.get(URL, headers=auth_headers)

    assert response.status_code == 200
    assert contacts(response) == ["a", "c"]
    assert page(response)["next_offset"] is None


@pytest.mark.parametrize(
    ("deleted", "expected"),
    [
        ("exclude", ["a", "c"]),
        ("include", ["a", "b", "c", "d"]),
        ("only", ["b", "d"]),
    ],
)
async def test_list_deleted_filter(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    deleted: str,
    expected: list[str],
) -> None:
    _ = seed(doubles)
    response = await client.get(URL, headers=auth_headers, params={"deleted": deleted})

    assert response.status_code == 200
    assert contacts(response) == expected


async def test_list_updated_since(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    _ = seed(doubles)
    response = await client.get(
        URL,
        headers=auth_headers,
        params={"deleted": "include", "updated_since": "2026-12-02T00:00:00+00:00"},
    )

    assert contacts(response) == ["c", "d"]


async def test_list_pagination_and_next_offset(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    _ = seed(doubles)
    params: dict[str, str | int] = {"deleted": "include", "limit": 3}
    first = await client.get(URL, headers=auth_headers, params=params)
    second = await client.get(URL, headers=auth_headers, params={**params, "offset": 3})

    assert contacts(first) == ["a", "b", "c"]
    assert page(first)["next_offset"] == 3
    assert contacts(second) == ["d"]
    assert page(second)["next_offset"] is None


async def test_list_exact_page_has_no_next_offset(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    _ = seed(doubles)
    response = await client.get(
        URL, headers=auth_headers, params={"deleted": "include", "limit": 4}
    )

    assert len(cast("list[object]", page(response)["items"])) == 4
    assert page(response)["next_offset"] is None


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
async def test_list_rejects_invalid_pagination(
    client: AsyncClient,
    auth_headers: dict[str, str],
    doubles: Doubles,
    params: dict[str, int],
) -> None:
    response = await client.get(URL, headers=auth_headers, params=params)
    assert response.status_code == 422
    assert doubles.repository.store == {}


# --- Escenario: detalle ---


async def test_detail_existing_returns_200_with_data(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(
        make_recording(status="done", transcription="Hola", language="es")
    )
    response = await client.get(f"{URL}/{recording.id}", headers=auth_headers)

    body = page(response)
    assert response.status_code == 200
    assert body["id"] == str(recording.id)
    assert body["contact"] == "Juan"
    assert body["status"] == "done"
    assert body["transcription"] == "Hola"
    assert body["audio_format"] == ".m4a"


async def test_detail_unknown_returns_404(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    response = await client.get(f"{URL}/{uuid.uuid4()}", headers=auth_headers)
    assert response.status_code == 404
    assert doubles.repository.store == {}


async def test_detail_deleted_returns_404(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(
        make_recording(deleted_at=datetime.datetime.now(tz=datetime.UTC))
    )
    response = await client.get(f"{URL}/{recording.id}", headers=auth_headers)
    assert response.status_code == 404


# --- Escenario: borrado ---


async def test_delete_active_returns_204_and_marks_deleted(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording())
    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert doubles.repository.deleted == [recording.id]
    assert recording.deleted_at is not None


async def test_delete_unknown_returns_404(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    response = await client.delete(f"{URL}/{uuid.uuid4()}", headers=auth_headers)
    assert response.status_code == 404
    assert doubles.repository.deleted == []


async def test_delete_twice_returns_404_the_second_time(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording())
    first = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)
    second = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert (first.status_code, second.status_code) == (204, 404)
    assert doubles.repository.deleted == [recording.id]

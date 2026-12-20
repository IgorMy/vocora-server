import uuid

from httpx import AsyncClient

from tests.recording.doubles import Doubles, make_recording

URL = "/v0/recording"


async def test_delete_aborts_open_jobs_and_audits_without_contact(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording())
    doubles.repository.open_jobs[recording.id] = [7, 8]

    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert doubles.job_manager.cancelled == [(7, True), (8, True)]
    assert doubles.repository.deleted == [recording.id]
    [entry] = [e for e in doubles.audit.entries if e.event == "Transcription cancelled"]
    assert entry.extra == {"recording_id": str(recording.id), "job_ids": [7, 8]}
    assert recording.contact not in str(entry.extra)


async def test_delete_without_open_jobs_cancels_nothing(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    recording = doubles.repository.add(make_recording(status="done"))

    response = await client.delete(f"{URL}/{recording.id}", headers=auth_headers)

    assert response.status_code == 204
    assert doubles.job_manager.cancelled == []
    assert doubles.repository.deleted == [recording.id]


async def test_delete_unknown_recording_cancels_nothing(
    client: AsyncClient, auth_headers: dict[str, str], doubles: Doubles
) -> None:
    response = await client.delete(f"{URL}/{uuid.uuid4()}", headers=auth_headers)

    assert response.status_code == 404
    assert doubles.job_manager.cancelled == []

import uuid

from fastapi import HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.recording.repository import RecordingRepository
from src.shared.audit_request.log import audit_log
from src.shared.queue.app import queue_app


async def delete_recording_service(
    session: AsyncSession, recording_id: uuid.UUID
) -> Response:
    repository = RecordingRepository(session)
    if await repository.get_active(recording_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recording not found")

    cancelled: list[int] = []
    for job_id in await repository.find_open_job_ids(recording_id):
        if await queue_app.job_manager.cancel_job_by_id_async(job_id, abort=True):
            cancelled.append(job_id)

    await repository.soft_delete(recording_id, actor="request")
    await audit_log("INFO", "Recording deleted", {"recording_id": str(recording_id)})
    if cancelled:
        await audit_log(
            "INFO",
            "Transcription cancelled",
            {"recording_id": str(recording_id), "job_ids": list(cancelled)},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

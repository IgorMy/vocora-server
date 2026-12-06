from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.health.worker.schema import WorkerStatusResponse
from src.health.worker.service import worker_status_service
from src.shared.auth import require_token

router = APIRouter(dependencies=[Depends(require_token)])


@router.get(
    "/worker",
    summary="Transcription worker status: down, idle or processing.",
    response_model=WorkerStatusResponse,
    responses={
        200: {"description": "Worker alive (idle or processing)"},
        401: {"description": "Invalid or missing token"},
        503: {"description": "Worker down, or database unavailable"},
    },
)
async def worker_status(
    result: Annotated[WorkerStatusResponse, Depends(worker_status_service)],
) -> JSONResponse:
    """503 when down, so Docker or a monitor can tell from the status code alone."""
    content = result.model_dump(mode="json")
    if result.recording_id is None:
        # Only "processing" carries the recording, as in the contract
        del content["recording_id"]
    return JSONResponse(
        status_code=503 if result.status == "down" else 200, content=content
    )

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.health.model.schema import ModelStatusResponse
from src.health.model.service import model_status_service
from src.shared.auth import require_token

router = APIRouter(prefix="/model", dependencies=[Depends(require_token)])


@router.get(
    "",
    summary="Transcription model status: files present and last integrity check.",
    response_model=ModelStatusResponse,
    responses={
        200: {"description": "Model ok, or present with integrity not checked yet"},
        401: {"description": "Invalid or missing token"},
        503: {"description": "Model missing, without manifest or corrupted"},
    },
)
async def model_status(
    result: Annotated[ModelStatusResponse, Depends(model_status_service)],
) -> JSONResponse:
    """Never loads the model: it only checks files and reads the last check."""
    return JSONResponse(
        status_code=200 if result.status in ("ok", "present") else 503,
        content=result.to_content(),
    )

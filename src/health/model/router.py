from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.health.model.load_schema import LoadTestResponse
from src.health.model.load_service import (
    get_load_test_service,
    request_load_test_service,
)
from src.health.model.schema import ModelStatusResponse
from src.health.model.service import model_status_service
from src.shared.auth import require_token
from src.shared.rate_limit import limiter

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


_POST_STATUS_CODES = {"queued": 202, "already_running": 409, "worker_down": 503}
_GET_STATUS_CODES = {"never_run": 404, "error": 503}


@router.post(
    "/load",
    summary="Queue a test that loads the model in the worker (only on request).",
    status_code=202,
    response_model=LoadTestResponse,
    responses={
        202: {"description": "Load test queued"},
        401: {"description": "Invalid or missing token"},
        409: {"description": "A load test is already queued or running"},
        429: {"description": "Too many requests (1 per minute)"},
        503: {"description": "Worker down: nothing is queued"},
    },
)
@limiter.limit("1/minute")  # pyright: ignore[reportUntypedFunctionDecorator, reportUnknownMemberType]
async def request_load_test(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    result: Annotated[LoadTestResponse, Depends(request_load_test_service)],
) -> JSONResponse:
    """Loading the model costs ~3.5 GB of memory: the API only queues the test."""
    return JSONResponse(
        status_code=_POST_STATUS_CODES[result.status], content=result.to_content()
    )


@router.get(
    "/load",
    summary="Result of the last load test of the model.",
    response_model=LoadTestResponse,
    responses={
        200: {"description": "Queued, running or ok"},
        401: {"description": "Invalid or missing token"},
        404: {"description": "No load test was ever requested"},
        503: {"description": "The last load test failed"},
    },
)
async def get_load_test(
    result: Annotated[LoadTestResponse, Depends(get_load_test_service)],
) -> JSONResponse:
    return JSONResponse(
        status_code=_GET_STATUS_CODES.get(result.status, 200),
        content=result.to_content(),
    )

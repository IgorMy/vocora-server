from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from scalar_fastapi import (
    Layout,
    get_scalar_api_reference,  # pyright: ignore[reportUnknownVariableType]
)
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware

from src.exception import rate_limit_exceeded_handler, unhandled_exception_handler
from src.health import router as health_router
from src.recording import router as recording_router
from src.shared.audit_request.middleware import audit_request_middleware
from src.shared.config import settings
from src.shared.database.engine import close_database, init_database
from src.shared.log_config import configure_logging
from src.shared.queue.app import queue_app
from src.shared.rate_limit import global_rate_limit_middleware, limiter
from src.shared.request_limit import RequestSizeLimitMiddleware
from src.shared.version import (
    API_PREFIX,
    DOCS_URL,
    OPENAPI_URL,
    VERSION,
)

configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):  # pyright: ignore[reportUnusedParameter]
    settings.recordings_dir.mkdir(parents=True, exist_ok=True)
    await init_database()
    async with queue_app.open_async():
        yield
    await close_database()


app = FastAPI(
    title="Vocora API",
    version=VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=OPENAPI_URL,
    lifespan=lifespan,
)
app.state.limiter = limiter

app.add_middleware(BaseHTTPMiddleware, dispatch=audit_request_middleware)
app.add_middleware(BaseHTTPMiddleware, dispatch=global_rate_limit_middleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(RequestSizeLimitMiddleware)

app.add_exception_handler(Exception, unhandled_exception_handler)
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)


@app.get(DOCS_URL, include_in_schema=False)
async def docs() -> HTMLResponse:
    return get_scalar_api_reference(
        openapi_url=OPENAPI_URL,
        title=app.title,
        layout=Layout.CLASSIC,
        authentication={"preferredSecurityScheme": "HTTPBearer"},
        persist_auth=True,
    )


app.include_router(health_router)

api_router = APIRouter(prefix=API_PREFIX)
api_router.include_router(recording_router)
app.include_router(api_router)

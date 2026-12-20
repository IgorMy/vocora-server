from typing import cast

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.shared.schema.response import ErrorResponse

MAX_REQUEST_SIZE = 3 * 100 * 1024 * 1024 + 1024 * 1024
REQUEST_TOO_LARGE_DETAIL = "Request body is too large"


class RequestTooLargeError(Exception):
    pass


class RequestSizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_size: int = MAX_REQUEST_SIZE) -> None:
        self.app: ASGIApp = app
        self.max_size: int = max_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if self._declared_size(scope) > self.max_size:
            await self._reject(scope, receive, send)
            return

        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(cast(bytes, message.get("body", b"")))
                if received > self.max_size:
                    raise RequestTooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except RequestTooLargeError:
            if started:
                raise
            await self._reject(scope, receive, send)

    @staticmethod
    def _declared_size(scope: Scope) -> int:
        value = Headers(scope=scope).get("content-length", "0")
        return int(value) if value.isdigit() else 0

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(
            status_code=413,
            content=ErrorResponse(detail=REQUEST_TOO_LARGE_DETAIL).model_dump(),
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)

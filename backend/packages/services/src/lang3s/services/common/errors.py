"""Catch-all handling for unexpected server errors.

Any exception that escapes the route and exception-handler stack is logged with its traceback and turned into a
generic 500 ``ErrorDetail``, so no internal detail (message, type, path) ever reaches the client.
"""

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lang3s.core import get_logger
from lang3s.services.common.exceptions import ErrorDetail

logger = get_logger(__name__)

INTERNAL_ERROR = ErrorDetail(code=500, detail="Internal server error", reason="internal_error")


class UnhandledExceptionMiddleware:
    """Pure ASGI middleware that converts unhandled exceptions into a generic 500 ``ErrorDetail``.

    If the response has already started (for example, a failing stream), the exception is logged and re-raised,
    because a second response cannot be sent.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception("Unhandled error processing %r %r", scope.get("method"), scope.get("path"))
            if response_started:
                raise
            response = JSONResponse(status_code=500, content=INTERNAL_ERROR.model_dump())
            await response(scope, receive, send)

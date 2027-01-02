import asyncio
import os
import signal
import sys
import time
from contextlib import asynccontextmanager, suppress
from queue import SimpleQueue
from threading import Thread
from types import FrameType

import uvicorn
from fastapi import (
    FastAPI,
    HTTPException,
    Request,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from uvicorn.config import STARTUP_FAILURE

from lang3s.core import config, get_logger
from lang3s.nlp.ontology import get_ontology, register_ontology_provider
from lang3s.services.apps.health import health_router
from lang3s.services.common.db import session_manager
from lang3s.services.common.errors import UnhandledExceptionMiddleware
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.job.router import jobs_router
from lang3s.services.domain.kb.router import kb_router
from lang3s.services.domain.metadata.router import metadata_router
from lang3s.services.domain.ontology.repository import db_ontology_provider
from lang3s.services.domain.ontology.router import ontology_router
from lang3s.services.domain.project.router import project_router
from lang3s.services.domain.search.router import search_router
from lang3s.services.domain.text.router import document_router, documents_router
from lang3s.services.domain.topic.worker import topic_model_worker

logger = get_logger(__name__)

OPENAPI_OPERATION_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})

# After SIGTERM: how long open requests may take, and when the process exits even if the shutdown has not finished.
GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS = 10
FORCED_EXIT_TIMEOUT_SECONDS = 20


@asynccontextmanager
async def lifespan(app: FastAPI):
    session_manager.init()
    register_ontology_provider(db_ontology_provider)
    get_ontology(refresh=True)
    worker_task = asyncio.create_task(topic_model_worker())
    try:
        yield
    finally:
        try:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if not worker_task.cancelled() or (current is not None and current.cancelling() > 0):
                    raise
            except Exception:
                logger.exception("Topic model worker failed")
        finally:
            if session_manager.is_initialized:
                await session_manager.close()


app = FastAPI(
    lifespan=lifespan,
    title="Lang3s Services",
    root_path="/api/py",
    docs_url="/api/py/docs",
)


def openapi_schema():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title="Lang3s Services API",
        version="1.0.0",
        routes=app.routes,
    )

    if "ErrorDetail" not in openapi_schema["components"]["schemas"]:
        openapi_schema["components"]["schemas"]["ErrorDetail"] = ErrorDetail.model_json_schema()

    for path_item in openapi_schema["paths"].values():
        for method, operation in path_item.items():
            if method not in OPENAPI_OPERATION_METHODS:
                continue
            operation.setdefault("responses", {})["500"] = {
                "description": "Internal Server Error",
                "content": {
                    "application/json": {
                        "schema": {
                            "$ref": "#/components/schemas/ErrorDetail",
                        },
                    },
                },
            }
            if "422" in operation["responses"]:
                operation["responses"]["422"] = {
                    "description": "Validation Error",
                    "content": {
                        "application/json": {
                            "schema": {
                                "$ref": "#/components/schemas/ErrorDetail",
                            },
                        },
                    },
                }

    openapi_schema["components"]["schemas"].pop("HTTPValidationError", None)
    openapi_schema["components"]["schemas"].pop("ValidationError", None)

    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = openapi_schema  # type:ignore

# Added before CORS so CORS stays outermost and generic 500 responses still carry CORS headers.
app.add_middleware(UnhandledExceptionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.cors_allowed_origins or ["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def global_http_exception_handler(
    _: Request,
    exc: HTTPException,
):
    error_data = ErrorDetail(code=exc.status_code, detail=str(exc.detail))
    return JSONResponse(
        status_code=exc.status_code,
        content=error_data.model_dump(),
    )


@app.exception_handler(CodedException)
async def global_coded_exception_handler(
    _: Request,
    exc: CodedException,
):
    error_data = ErrorDetail(code=exc.code, detail=str(exc), reason=exc.reason)
    return JSONResponse(
        status_code=exc.code,
        content=error_data.model_dump(exclude_none=True),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _: Request,
    exc: RequestValidationError,
):
    error_message = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ()))
        msg = error.get("msg", "Validation error")
        error_message.append(f"{loc}: {msg}" if loc else str(msg))
    error_response = ErrorDetail(code=422, detail="\n".join(error_message), reason="validation_error")
    return JSONResponse(
        status_code=422,
        content=error_response.model_dump(),
    )


app.include_router(ontology_router)
app.include_router(metadata_router)
app.include_router(document_router)
app.include_router(documents_router)
app.include_router(jobs_router)
app.include_router(analytics_router)
app.include_router(kb_router)
app.include_router(search_router)
app.include_router(project_router)
app.include_router(health_router)


class _Server(uvicorn.Server):
    """A uvicorn server that ends the process if shutting down after SIGTERM takes too long.

    The time limit covers what cannot be cancelled, such as a topic job running in a thread.
    """

    def __init__(self, server_config: uvicorn.Config, forced_exit_timeout: float) -> None:
        super().__init__(server_config)
        self._forced_exit_timeout = forced_exit_timeout
        # SimpleQueue.put is safe to call from a signal handler, unlike starting a thread or setting an Event.
        self._sigterm_received: SimpleQueue[None] = SimpleQueue()

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if sig == signal.SIGTERM:
            self._sigterm_received.put(None)
        super().handle_exit(sig, frame)

    def force_exit_after_sigterm(self) -> None:
        self._sigterm_received.get()
        time.sleep(self._forced_exit_timeout)
        logger.warning("Shutdown did not finish within %s seconds, forcing exit", self._forced_exit_timeout)
        os._exit(1)


def run() -> None:
    """Serve the API until SIGTERM or Ctrl+C. A clean stop after SIGTERM exits with code 0."""
    server = _Server(
        uvicorn.Config(
            app,
            host="0.0.0.0",
            port=config.main_api_port,
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS,
        ),
        FORCED_EXIT_TIMEOUT_SECONDS,
    )
    # uvicorn restores this handler after its shutdown and raises the signal again, which would kill the process.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    Thread(target=server.force_exit_after_sigterm, daemon=True).start()
    with suppress(KeyboardInterrupt):
        server.run()
    if not server.started:
        sys.exit(STARTUP_FAILURE)


if __name__ == "__main__":
    run()

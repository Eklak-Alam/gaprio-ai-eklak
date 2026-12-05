"""The HTTP service: `uvicorn app.main:app --port 8001`.

Errors leave as {"detail": "<code>", "message": "..."} with the error's status. gaprio-backend reads
`detail` (e.g. it retries once on 502 invalid_citation). Record text and secrets never appear in errors.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.container import build
from app.core.config import Settings, get_settings
from app.core.errors import BackendError, GaprioError
from app.core.logging import get_logger, setup_logging

logger = get_logger("api")


def create_app(settings: Settings | None = None, *, with_container: bool = True) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if with_container and getattr(app.state, "container", None) is None:
            app.state.container = build(settings)
        logger.info("%s %s ready (%s)", settings.service_name, settings.version, settings.environment)
        try:
            yield
        finally:
            c = getattr(app.state, "container", None)
            if c is not None and with_container:
                await c.close()

    app = FastAPI(title="Gaprio AI", version=settings.version, lifespan=lifespan, docs_url=None if settings.is_production else "/docs")
    app.state.settings = settings
    app.state.container = None

    @app.exception_handler(GaprioError)
    async def gaprio_error(_: Request, exc: GaprioError) -> JSONResponse:
        # A failure of a service *we* called is a bad gateway for our caller, whatever it answered us
        status = 502 if isinstance(exc, BackendError) else exc.status
        if status >= 500:
            logger.warning("request failed: %s", exc.code)
        return JSONResponse(status_code=status, content={"detail": exc.code, "message": exc.message[:200], "retryable": exc.retryable})

    app.include_router(router)
    return app


app = create_app()

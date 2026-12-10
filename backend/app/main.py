from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.food import router as food_router
from app.api.v1.housing import router as housing_router
from app.api.v1.plans import router as plans_router
from app.api.v1.routes import router
from app.config import get_settings
from app.errors import install_error_handlers

log = logging.getLogger("app.request")


def create_app() -> FastAPI:
    settings = get_settings()  # raises on unsafe production config

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        from app.workers import handlers  # noqa: F401  (registers job kinds)
        from app.workers.jobs import start_embedded_worker, stop_embedded_worker

        if settings.run_embedded_worker:
            start_embedded_worker()
        yield
        stop_embedded_worker()

    app = FastAPI(
        lifespan=lifespan,
        title="Student Cost-of-Living Optimizer API",
        version="1.1.0",
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
    )
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = rid[:64]
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        # Log only method, path, status and timing: never bodies, profiles or posts.
        log.info(
            "request_id=%s method=%s path=%s status=%s ms=%.1f",
            request.state.request_id,
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - start) * 1000,
        )
        return response

    @app.get("/api/v1/health")
    def health() -> dict[str, str | bool]:
        return {"status": "ok", "demo_mode": settings.demo_mode}

    app.include_router(router)
    app.include_router(food_router)
    app.include_router(housing_router)
    app.include_router(plans_router)
    return app


app = create_app()

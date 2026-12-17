"""FastAPI application factory."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.agent.graph import build_agent, create_chat_model
from app.agent.tools import build_tools
from app.api.routes import chat, conversations, health
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import request_id_ctx, setup_logging
from app.core.observability import configure_langsmith
from app.core.security import MaxBodySizeMiddleware, SecurityHeadersMiddleware
from app.db.repositories import create_repository

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # ---- startup (≈ code before server.listen in Node) ----
    settings = get_settings()
    app.state.repository = create_repository(settings.database_url.get_secret_value())
    if settings.openai_api_key.get_secret_value():
        app.state.agent = build_agent(create_chat_model(settings), build_tools(settings))
    else:
        # Dev without a key: everything works except /api/chat/stream (returns 503).
        app.state.agent = None
        logger.warning("OPENAI_API_KEY is not set: chat is disabled")
    yield
    # ---- shutdown (≈ process.on("SIGTERM")) ----
    await app.state.repository.close()


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)
    configure_langsmith(settings)

    app = FastAPI(
        title="ConvoGPT API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.app_env != "production" else None,
    )

    # Starlette runs the LAST added middleware FIRST (outermost).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.app_env == "production")

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id_ctx.set(rid)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["x-request-id"] = rid
        return response

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(conversations.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    return app


app = create_app()

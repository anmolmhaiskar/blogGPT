"""FastAPI application factory."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.agent.graph import build_agent, create_chat_model
from app.agent.tools import build_tools
from app.api.routes import blogs, chat, conversations, health
from app.blog.deps import (
    BlogNotConfiguredError,
    ImageDeps,
    ResearchDeps,
    WritingDeps,
    create_image_deps,
    create_research_deps,
    create_writing_deps,
)
from app.blog.runner import BlogRunner
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import request_id_ctx, setup_logging
from app.core.observability import configure_langsmith
from app.core.security import MaxBodySizeMiddleware, SecurityHeadersMiddleware
from app.db.repositories import create_storage
from app.db.repositories.blog_base import BlogRepository
from app.storage.media import LocalMediaStorage, MediaStorage

logger = logging.getLogger(__name__)


def create_blog_runner(
    settings: Settings, storage_blogs: BlogRepository, media: MediaStorage
) -> BlogRunner:
    """The blog runner, with whichever AI dependencies the configured keys allow."""
    research: ResearchDeps | None = None
    writing: WritingDeps | None = None
    images: ImageDeps | None = None
    try:
        research = create_research_deps(settings)
    except BlogNotConfiguredError as exc:
        logger.warning("Blog research is disabled: %s", exc)
    try:
        writing = create_writing_deps(settings)
    except BlogNotConfiguredError as exc:
        logger.warning("Blog writing is disabled: %s", exc)
    try:
        images = create_image_deps(settings)
    except BlogNotConfiguredError as exc:
        logger.warning("Blog images are disabled: %s", exc)
    return BlogRunner(
        storage_blogs,
        research=research,
        writing=writing,
        images=images,
        media=media,
        max_jobs=settings.blog_max_running_jobs,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # ---- startup (≈ code before server.listen in Node) ----
    settings = get_settings()
    storage = create_storage(settings.database_url.get_secret_value())
    app.state.repository = storage.conversations  # chat code keeps using this name
    app.state.blog_repository = storage.blogs
    app.state.media = LocalMediaStorage(settings.media_dir)
    runner = create_blog_runner(settings, storage.blogs, app.state.media)
    await runner.recover()  # blogs a restart left mid-job get a status the author can act on
    app.state.blog_runner = runner
    if settings.openai_api_key.get_secret_value():
        app.state.agent = build_agent(create_chat_model(settings), build_tools(settings))
    else:
        # Dev without a key: everything works except /api/chat/stream (returns 503).
        app.state.agent = None
        logger.warning("OPENAI_API_KEY is not set: chat is disabled")
    yield
    # ---- shutdown (≈ process.on("SIGTERM")) ----
    await runner.shutdown()  # cancel background jobs before closing the connections
    await storage.close()  # one shared connection pool for all repositories


def create_app(settings: Settings | None = None) -> FastAPI:
    """`settings`: tests pass their own (e.g. a temporary media folder); default: from env."""
    settings = settings or get_settings()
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
    app.include_router(blogs.router, prefix="/api")
    # Blog pictures: only the blogs/ folder is public (not the demo output next to it).
    # check_dir=False: the folder appears with the first picture.
    app.mount(
        "/media/blogs",
        StaticFiles(directory=settings.media_dir / "blogs", check_dir=False),
        name="media",
    )
    return app


app = create_app()

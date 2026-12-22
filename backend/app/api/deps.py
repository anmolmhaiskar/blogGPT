"""Shared FastAPI dependencies.

`Depends(get_repository)` is FastAPI's dependency injection: a route *declares* what it
needs and FastAPI calls this function to supply it. Express parallel: middleware that sets
`req.repo`, but explicit and easy to swap in tests with `app.dependency_overrides`.

Both objects are created once at startup (see `lifespan` in main.py) and kept on `app.state`.
"""

from typing import Annotated

from fastapi import Depends, Request

from app.agent.graph import Agent
from app.blog.runner import BlogRunner
from app.core.errors import ServiceUnavailableError
from app.db.repositories.base import ConversationRepository
from app.db.repositories.blog_base import BlogRepository
from app.storage.media import MediaStorage


def get_repository(request: Request) -> ConversationRepository:
    repo: ConversationRepository = request.app.state.repository
    return repo


def get_blog_repository(request: Request) -> BlogRepository:
    repo: BlogRepository = request.app.state.blog_repository
    return repo


def get_media(request: Request) -> MediaStorage:
    media: MediaStorage = request.app.state.media
    return media


def get_blog_runner(request: Request) -> BlogRunner:
    runner: BlogRunner = request.app.state.blog_runner
    return runner


def get_agent(request: Request) -> Agent:
    agent: Agent | None = getattr(request.app.state, "agent", None)
    if agent is None:
        raise ServiceUnavailableError("The AI model is not configured (set OPENAI_API_KEY).")
    return agent


RepositoryDep = Annotated[ConversationRepository, Depends(get_repository)]
AgentDep = Annotated[Agent, Depends(get_agent)]
BlogRepositoryDep = Annotated[BlogRepository, Depends(get_blog_repository)]
MediaDep = Annotated[MediaStorage, Depends(get_media)]
BlogRunnerDep = Annotated[BlogRunner, Depends(get_blog_runner)]

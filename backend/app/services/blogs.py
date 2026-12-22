"""Blog business logic: the status transitions. The slow AI work runs in BlogRunner.

Every transition is a compare-and-set on `status` (repository `expected_status=`), so a
double click or two tabs can't start two jobs: the loser gets a 409.

    researching → awaiting_approval → writing → awaiting_review → done
                                         ↑______ edit / reject ______|
    (failed → retry → researching or writing)
"""

import uuid
from collections.abc import Awaitable, Callable

from app.blog.domain import (
    Blog,
    BlogNotFoundError,
    BlogOptions,
    BlogPatch,
    BlogStateConflictError,
    BlogStatus,
    BlogSummary,
    Outline,
)
from app.blog.runner import BlogRunner, RevisionAction
from app.blog.writing import MAX_EDIT_ROUNDS
from app.core.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    TooManyRequestsError,
)
from app.db.repositories.blog_base import BlogRepository
from app.schemas.blog import ReviewAction
from app.storage.media import MediaStorage, blog_prefix

NOT_FOUND = "Blog not found."
NOT_CONFIGURED = "The blog writer is not configured (set {keys})."
BUSY = "Too many blogs are being worked on right now. Please try again in a minute."
EDIT_LIMIT = f"You've used all {MAX_EDIT_ROUNDS} edits for this blog. Approve it or delete it."


def _status_label(status: BlogStatus) -> str:
    return status.value.replace("_", " ")


async def _guard[T](call: Callable[[], Awaitable[T]], verb: str) -> T:
    """Turn repository errors into API errors with a message the author can act on."""
    try:
        return await call()
    except BlogNotFoundError:
        raise NotFoundError(NOT_FOUND) from None
    except BlogStateConflictError as exc:
        raise ConflictError(
            f"This blog is {_status_label(exc.actual)}, so it can't be {verb} right now."
        ) from None


async def _transition(
    repo: BlogRepository, blog_id: uuid.UUID, expected: BlogStatus, patch: BlogPatch, verb: str
) -> Blog:
    return await _guard(lambda: repo.update_blog(blog_id, patch, expected_status=expected), verb)


def _require_research(runner: BlogRunner) -> None:
    if not runner.can_research:
        raise ServiceUnavailableError(NOT_CONFIGURED.format(keys="OPENAI_API_KEY, TAVILY_API_KEY"))


def _require_writer(runner: BlogRunner) -> None:
    if not runner.can_write:
        raise ServiceUnavailableError(NOT_CONFIGURED.format(keys="OPENAI_API_KEY"))


def _require_capacity(runner: BlogRunner) -> None:
    if not runner.has_capacity():
        raise TooManyRequestsError(BUSY)


# A new job always starts with a clean slate: no old error, no old progress.
def _start(status: BlogStatus) -> BlogPatch:
    return {"status": status, "stage": None, "error": None}


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


async def list_blogs(repo: BlogRepository) -> list[BlogSummary]:
    return await repo.list_blogs()


async def get_blog(repo: BlogRepository, blog_id: uuid.UUID) -> Blog:
    blog = await repo.get_blog(blog_id)
    if blog is None:
        raise NotFoundError(NOT_FOUND)
    return blog


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------


async def create_blog(
    repo: BlogRepository, runner: BlogRunner, topic: str, options: BlogOptions
) -> Blog:
    _require_research(runner)
    if options.images and not runner.can_make_images:
        raise ServiceUnavailableError(
            "Images are not configured (set OPENAI_API_KEY). Turn images off to continue."
        )
    _require_capacity(runner)
    blog = await repo.create_blog(topic, options)  # starts as `researching`
    runner.start_research(blog.id)
    return blog


async def update_outline(repo: BlogRepository, blog_id: uuid.UUID, outline: Outline) -> Blog:
    """Save the author's outline edits. Citations may only point at the blog's own sources."""
    blog = await get_blog(repo, blog_id)
    known = {source.id for source in blog.sources}
    cleaned = Outline(
        title=outline.title.strip() or blog.title,
        sections=[
            section.model_copy(
                update={
                    "heading": section.heading.strip() or section.heading,
                    "key_points": [p.strip() for p in section.key_points if p.strip()],
                    "source_ids": list(dict.fromkeys(i for i in section.source_ids if i in known)),
                }
            )
            for section in outline.sections
        ],
    )
    return await _transition(
        repo,
        blog_id,
        BlogStatus.AWAITING_APPROVAL,
        {"outline": cleaned, "title": cleaned.title},
        "edited",
    )


async def approve_outline(repo: BlogRepository, runner: BlogRunner, blog_id: uuid.UUID) -> Blog:
    _require_writer(runner)
    _require_capacity(runner)
    blog = await _transition(
        repo, blog_id, BlogStatus.AWAITING_APPROVAL, _start(BlogStatus.WRITING), "approved"
    )
    runner.start_writing(blog_id)
    return blog


async def review(
    repo: BlogRepository,
    runner: BlogRunner,
    blog_id: uuid.UUID,
    action: ReviewAction,
    instructions: str,
) -> Blog:
    """The author's verdict on the whole blog: approve (done), edit or reject (rewrite)."""
    if action == "approve":
        return await _transition(
            repo, blog_id, BlogStatus.AWAITING_REVIEW, _start(BlogStatus.DONE), "approved"
        )

    blog = await get_blog(repo, blog_id)
    if blog.status is BlogStatus.AWAITING_REVIEW and blog.revision_count >= MAX_EDIT_ROUNDS:
        raise ConflictError(EDIT_LIMIT)
    _require_writer(runner)
    _require_capacity(runner)
    revision: RevisionAction = action
    updated = await _transition(
        repo, blog_id, BlogStatus.AWAITING_REVIEW, _start(BlogStatus.WRITING), "changed"
    )
    runner.start_revision(blog_id, revision, instructions)
    return updated


async def retry(repo: BlogRepository, runner: BlogRunner, blog_id: uuid.UUID) -> Blog:
    """Restart a failed blog from the last step that worked."""
    blog = await get_blog(repo, blog_id)
    if blog.status is not BlogStatus.FAILED:
        label = _status_label(blog.status)
        raise ConflictError(f"This blog is {label}, so there's nothing to retry.")
    needs_research = blog.outline is None
    if needs_research:
        _require_research(runner)
    else:
        _require_writer(runner)
    _require_capacity(runner)
    target = BlogStatus.RESEARCHING if needs_research else BlogStatus.WRITING
    updated = await _transition(repo, blog_id, BlogStatus.FAILED, _start(target), "retried")
    if needs_research:
        runner.start_research(blog_id)
    else:
        runner.start_writing(blog_id)
    return updated


async def delete_blog(
    repo: BlogRepository, runner: BlogRunner, media: MediaStorage, blog_id: uuid.UUID
) -> None:
    await runner.cancel(blog_id)  # stop paying for work nobody will see
    if not await repo.delete_blog(blog_id):
        raise NotFoundError(NOT_FOUND)
    await media.delete_prefix(blog_prefix(blog_id))

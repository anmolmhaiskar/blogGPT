"""Runs the blog's slow AI work (research, writing, revising) in the background.

The API only flips the blog's status (compare-and-set) and asks the runner to start a job;
the job saves its progress (`stage`) and its result to the database, and the UI polls
GET /api/blogs/{id}. Express parallel: firing an async function without awaiting it, plus
a Map of running promises so they can be cancelled and awaited on shutdown.

Single-process on purpose (asyncio tasks): fine for one server. Everything goes through
this class, so it can move to a job queue (e.g. ARQ + Redis) later without touching routes.

Failures:
- research or the FIRST draft fails  → status `failed` (the author can retry);
- an edit or reject fails            → back to `awaiting_review`, previous draft kept;
- the blog was deleted meanwhile     → the job stops quietly.
`error` only ever holds a message that is safe to show; details go to the logs.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal

from app.blog.deps import ImageDeps, ResearchDeps, WritingDeps
from app.blog.domain import (
    Blog,
    BlogDraft,
    BlogNotFoundError,
    BlogStateConflictError,
    BlogStatus,
    WrittenSection,
)
from app.blog.images import STAGE_GENERATING_IMAGES, generate_images
from app.blog.research import ResearchError, run_research
from app.blog.writing import (
    STAGE_WRITING_SECTIONS,
    ImageRef,
    WritingContext,
    WritingError,
    assemble,
    revise_draft,
    write_draft,
)
from app.db.repositories.blog_base import BlogRepository
from app.storage.media import MediaStorage

logger = logging.getLogger(__name__)

RevisionAction = Literal["edit", "reject"]
Job = Callable[[uuid.UUID], Awaitable[None]]

GENERIC_ERROR = "Something went wrong. Please try again."
EDIT_FAILED = "Your change couldn't be applied: {reason}"
INTERRUPTED = "Interrupted by a server restart. Please retry."
EDIT_INTERRUPTED = "Your last change was interrupted by a server restart. Please try again."

# Statuses with a job behind them. A blog in one of these with no running task is orphaned.
BUSY = (BlogStatus.RESEARCHING, BlogStatus.WRITING)


class BlogRunner:
    """Starts and tracks background jobs. `research` / `writing` / `images` are None when the
    keys they need are missing: the service then refuses to start that kind of work (503).
    `media` stores the picture files (needed only with `images`)."""

    def __init__(
        self,
        repo: BlogRepository,
        *,
        research: ResearchDeps | None,
        writing: WritingDeps | None,
        images: ImageDeps | None = None,
        media: MediaStorage | None = None,
        max_jobs: int = 3,
    ) -> None:
        self._repo = repo
        self._research = research
        self._writing = writing
        self._images = images if media is not None else None
        self._media = media
        self._max_jobs = max_jobs
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    # ---- what the service asks before changing a status ----

    @property
    def can_research(self) -> bool:
        return self._research is not None

    @property
    def can_write(self) -> bool:
        return self._writing is not None

    @property
    def can_make_images(self) -> bool:
        return self._images is not None

    def has_capacity(self) -> bool:
        return len(self._tasks) < self._max_jobs

    def is_running(self, blog_id: uuid.UUID) -> bool:
        return blog_id in self._tasks

    # ---- starting jobs (the blog's status was already set by the service) ----

    def start_research(self, blog_id: uuid.UUID) -> None:
        self._start(blog_id, BlogStatus.RESEARCHING, BlogStatus.FAILED, "", self._do_research)

    def start_writing(self, blog_id: uuid.UUID) -> None:
        self._start(blog_id, BlogStatus.WRITING, BlogStatus.FAILED, "", self._do_write)

    def start_revision(self, blog_id: uuid.UUID, action: RevisionAction, instructions: str) -> None:
        # A failed change must not lose the draft the author already has.
        async def job(blog_id: uuid.UUID) -> None:
            await self._do_revise(blog_id, action, instructions)

        self._start(blog_id, BlogStatus.WRITING, BlogStatus.AWAITING_REVIEW, EDIT_FAILED, job)

    # ---- lifecycle ----

    async def cancel(self, blog_id: uuid.UUID) -> None:
        """Stop the blog's job (if any) and wait until it has stopped."""
        task = self._tasks.get(blog_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def wait_idle(self) -> None:
        """Wait until no job is running (tests use this instead of sleeping)."""
        while self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def shutdown(self) -> None:
        """App shutdown: cancel every job. Their blogs are picked up by `recover()` next start."""
        for task in self._tasks.values():
            task.cancel()
        await self.wait_idle()

    async def recover(self) -> None:
        """App startup: a blog left `researching`/`writing` by a restart has no job any more.
        Move it somewhere the author can act: a failed revision goes back to review."""
        for summary in await self._repo.list_blogs():
            if summary.status not in BUSY or self.is_running(summary.id):
                continue
            blog = await self._repo.get_blog(summary.id)
            if blog is None:
                continue
            back_to_review = blog.status is BlogStatus.WRITING and blog.draft is not None
            status = BlogStatus.AWAITING_REVIEW if back_to_review else BlogStatus.FAILED
            try:
                await self._repo.update_blog(
                    blog.id,
                    {
                        "status": status,
                        "stage": None,
                        "error": EDIT_INTERRUPTED if back_to_review else INTERRUPTED,
                    },
                    expected_status=blog.status,
                )
                logger.warning("blog %s: recovered after restart (was %s)", blog.id, blog.status)
            except (BlogNotFoundError, BlogStateConflictError):
                pass  # changed meanwhile: nothing to recover

    # ---- internals ----

    def _start(
        self,
        blog_id: uuid.UUID,
        busy: BlogStatus,
        on_failure: BlogStatus,
        error_format: str,
        job: Job,
    ) -> None:
        """busy: the status the job runs in (failures are saved only if it's still that).
        on_failure / error_format: where a failed job leaves the blog, and how its reason
        is worded ("" = as is)."""
        if blog_id in self._tasks:  # the status compare-and-set should make this impossible
            raise RuntimeError(f"blog {blog_id} already has a running job")
        task = asyncio.create_task(
            self._run(blog_id, busy, on_failure, error_format, job), name=f"blog-{blog_id}"
        )
        self._tasks[blog_id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self._tasks.get(blog_id) is done:
                del self._tasks[blog_id]

        task.add_done_callback(forget)

    async def _run(
        self,
        blog_id: uuid.UUID,
        busy: BlogStatus,
        on_failure: BlogStatus,
        error_format: str,
        job: Job,
    ) -> None:
        """Run a job; turn any failure into a safe message on the blog."""
        try:
            await job(blog_id)
            return
        except (BlogNotFoundError, BlogStateConflictError):
            logger.info("blog %s: deleted or changed while working; job stopped", blog_id)
            return
        except (ResearchError, WritingError) as exc:
            reason = str(exc)
            logger.info("blog %s: job failed: %s", blog_id, reason)
        except Exception:  # last line of defence; details go to the logs
            logger.exception("blog %s: job crashed", blog_id)
            reason = GENERIC_ERROR
        message = error_format.format(reason=reason) if error_format else reason
        with contextlib.suppress(BlogNotFoundError, BlogStateConflictError):  # deleted meanwhile
            await self._repo.update_blog(
                blog_id,
                {"status": on_failure, "stage": None, "error": message},
                expected_status=busy,
            )

    async def _progress(self, blog_id: uuid.UUID, status: BlogStatus, stage: str) -> None:
        """Save progress. Best effort: a lost progress update must not fail the job."""
        try:
            await self._repo.update_blog(blog_id, {"stage": stage}, expected_status=status)
        except (BlogNotFoundError, BlogStateConflictError):
            logger.info("blog %s: progress not saved (blog changed)", blog_id)

    async def _load(self, blog_id: uuid.UUID) -> Blog:
        blog = await self._repo.get_blog(blog_id)
        if blog is None:
            raise BlogNotFoundError(blog_id)
        return blog

    async def _do_research(self, blog_id: uuid.UUID) -> None:
        assert self._research is not None  # the service checks can_research first
        blog = await self._load(blog_id)

        async def on_stage(stage: str) -> None:
            await self._progress(blog_id, BlogStatus.RESEARCHING, stage)

        result = await run_research(self._research, blog.topic, blog.options, on_stage=on_stage)
        await self._repo.update_blog(
            blog_id,
            {
                "title": result.outline.title,
                "outline": result.outline,
                "sources": result.sources,
                "status": BlogStatus.AWAITING_APPROVAL,
                "stage": None,
                "error": None,
            },
            expected_status=BlogStatus.RESEARCHING,
        )

    def _context(self, blog: Blog) -> WritingContext:
        if blog.outline is None:
            raise WritingError("This blog has no outline yet.")
        return WritingContext(
            topic=blog.topic, options=blog.options, outline=blog.outline, sources=blog.sources
        )

    def _progress_callbacks(
        self, blog_id: uuid.UUID, section_count: int
    ) -> tuple[
        Callable[[str], Awaitable[None]],
        Callable[[int, WrittenSection], Awaitable[None]],
        Callable[[int, int], Awaitable[None]],
    ]:
        """Progress savers: (stage, section done, images done/total), sharing one lock."""
        done = 0
        # Sections finish in parallel: without the lock, "1/3" could be saved after "2/3"
        # and the progress would go backwards.
        lock = asyncio.Lock()

        async def on_stage(stage: str) -> None:
            if stage == STAGE_WRITING_SECTIONS:
                stage = f"{stage}:0/{section_count}"
            async with lock:
                await self._progress(blog_id, BlogStatus.WRITING, stage)

        async def on_section_done(_index: int, _section: WrittenSection) -> None:
            nonlocal done
            async with lock:
                done += 1
                stage = f"{STAGE_WRITING_SECTIONS}:{done}/{section_count}"
                await self._progress(blog_id, BlogStatus.WRITING, stage)

        async def on_images(made: int, total: int) -> None:
            async with lock:
                stage = f"{STAGE_GENERATING_IMAGES}:{made}/{total}"
                await self._progress(blog_id, BlogStatus.WRITING, stage)

        return on_stage, on_section_done, on_images

    def _image_job(
        self,
        blog: Blog,
        title: str,
        on_images: Callable[[int, int], Awaitable[None]],
    ) -> Callable[[list[WrittenSection]], Awaitable[None]] | None:
        """The pictures still missing, made alongside the intro/conclusion (None = no images)."""
        if not (blog.options.images and self._images is not None and self._media is not None):
            return None
        images, media = self._images, self._media
        existing = {image.section_index for image in blog.images}  # edits never pay twice

        async def run(sections: list[WrittenSection]) -> None:
            await generate_images(
                images,
                blog_id=blog.id,
                title=title,
                sections=sections,
                existing=existing,
                media=media,
                repo=self._repo,
                on_progress=on_images,
            )

        return run

    async def _do_write(self, blog_id: uuid.UUID) -> None:
        assert self._writing is not None  # the service checks can_write first
        blog = await self._load(blog_id)
        ctx = self._context(blog)
        on_stage, on_section_done, on_images = self._progress_callbacks(
            blog_id, len(ctx.outline.sections)
        )
        draft = await write_draft(
            self._writing,
            ctx,
            on_stage=on_stage,
            on_section_done=on_section_done,
            after_sections=self._image_job(blog, ctx.outline.title, on_images),
        )
        await self._save_draft(blog, draft, revision_count=blog.revision_count)

    async def _do_revise(
        self, blog_id: uuid.UUID, action: RevisionAction, instructions: str
    ) -> None:
        assert self._writing is not None
        blog = await self._load(blog_id)
        ctx = self._context(blog)
        if blog.draft is None:
            raise WritingError("There is no draft to change yet.")
        on_stage, on_section_done, on_images = self._progress_callbacks(
            blog_id, len(ctx.outline.sections)
        )
        image_job = self._image_job(blog, blog.draft.title, on_images)
        if action == "edit":
            draft = await revise_draft(
                self._writing, ctx, blog.draft, instructions, on_stage=on_stage
            )
            if image_job is not None:  # only a section that newly got a marker
                await image_job(draft.sections)
        else:
            draft = await write_draft(
                self._writing,
                ctx,
                guidance=instructions,
                on_stage=on_stage,
                on_section_done=on_section_done,
                after_sections=image_job,
            )
        # Only a change that worked uses up one of the author's edit rounds.
        await self._save_draft(blog, draft, revision_count=blog.revision_count + 1)

    def image_refs(self, blog: Blog) -> dict[int, ImageRef]:
        """Section index → its picture (the first one saved for that section)."""
        refs: dict[int, ImageRef] = {}
        if self._media is None:
            return refs
        for image in blog.images:
            if image.section_index not in refs:
                refs[image.section_index] = ImageRef(
                    url=self._media.url_for(image.storage_key), alt=image.alt_text
                )
        return refs

    async def _save_draft(self, blog: Blog, draft: BlogDraft, *, revision_count: int) -> None:
        current = await self._load(blog.id)  # re-read: pictures were added while writing
        assembled = assemble(draft, blog.sources, blog.options, self.image_refs(current))
        await self._repo.update_blog(
            blog.id,
            {
                "title": draft.title,
                "draft": draft,
                "content_md": assembled.content_md,
                "revision_count": revision_count,
                "status": BlogStatus.AWAITING_REVIEW,
                "stage": None,
                "error": None,
            },
            expected_status=BlogStatus.WRITING,
        )
        logger.info("blog %s: draft ready (%d words)", blog.id, assembled.word_count)

"""Generating a blog's pictures, one per section that has an [[IMAGE: ...]] marker.

The section writer already chose the spot and described the picture for THAT spot, so the
prompt here stays short and specific:

    blog title + section heading + the writer's description + the paragraph it sits after
    + one house style (so all pictures in a post look like a set)

A picture that fails is skipped (its marker is simply removed when the blog is assembled):
an image is never worth failing a whole blog for.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Collection

from app.blog import prompts
from app.blog.deps import ImageDeps
from app.blog.domain import NewBlogImage, WrittenSection
from app.blog.writing import MAX_IMAGE_DESCRIPTION, find_image_marker, paragraph_before_marker
from app.db.repositories.blog_base import BlogRepository
from app.storage.media import MediaStorage, blog_image_key

logger = logging.getLogger(__name__)

STAGE_GENERATING_IMAGES = "generating_images"

OnImagesProgress = Callable[[int, int], Awaitable[None]]  # (done, total)


def image_prompt(title: str, section: WrittenSection, description: str) -> str:
    return prompts.IMAGE_GENERATION.format(
        title=" ".join(title.split()),
        heading=" ".join(section.heading.split()),
        description=description,
        context=paragraph_before_marker(section.body) or section.heading,
    )


def images_to_make(
    sections: list[WrittenSection], existing: Collection[int]
) -> list[tuple[int, str]]:
    """(section index, description) for every marker that has no picture yet."""
    return [
        (index, description)
        for index, section in enumerate(sections)
        if index not in existing and (description := find_image_marker(section.body))
    ]


async def generate_images(
    deps: ImageDeps,
    *,
    blog_id: uuid.UUID,
    title: str,
    sections: list[WrittenSection],
    existing: Collection[int],
    media: MediaStorage,
    repo: BlogRepository,
    on_progress: OnImagesProgress | None = None,
) -> int:
    """Make the missing pictures (at most `deps.max_concurrent` at once); save each file and
    its `blog_images` row. Returns how many were made. Edits keep existing pictures, so a
    section is only ever illustrated once (no paying twice)."""
    todo = images_to_make(sections, existing)
    if not todo:
        return 0
    limit = asyncio.Semaphore(deps.max_concurrent)
    done = 0
    lock = asyncio.Lock()
    if on_progress is not None:
        await on_progress(0, len(todo))

    async def make(index: int, description: str) -> bool:
        nonlocal done
        prompt = image_prompt(title, sections[index], description)
        key = blog_image_key(blog_id, uuid.uuid4(), deps.client.format)
        async with limit:
            try:
                data = await deps.client.generate(prompt)
                await media.save(key, data)
            except Exception:  # skipped, not fatal: the marker is dropped at assembly
                logger.warning(
                    "blog %s: image for section %d failed", blog_id, index, exc_info=True
                )
                return False
        # A deleted blog raises BlogNotFoundError here, which stops the job (as it should).
        await repo.add_image(
            blog_id,
            NewBlogImage(
                section_index=index,
                prompt=prompt,
                alt_text=description[:MAX_IMAGE_DESCRIPTION],
                storage_key=key,
            ),
        )
        async with lock:
            done += 1
            if on_progress is not None:
                await on_progress(done, len(todo))
        return True

    results = await asyncio.gather(*(make(i, d) for i, d in todo))
    made = sum(results)
    logger.info("blog %s: %d/%d images made", blog_id, made, len(todo))
    return made

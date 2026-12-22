"""The blog storage "interface". Services and the blog runner depend on this, never on SQLAlchemy.

Same idea as ConversationRepository (base.py): a `Protocol` is Python's TypeScript
`interface`. To store blogs somewhere else, write a class with these methods and return it
from `create_storage()` in `app/db/repositories/__init__.py`.
"""

import uuid
from typing import Protocol

from app.blog.domain import (
    Blog,
    BlogImage,
    BlogOptions,
    BlogPatch,
    BlogStatus,
    BlogSummary,
    NewBlogImage,
)


class BlogRepository(Protocol):
    async def list_blogs(self) -> list[BlogSummary]:
        """All blogs, most recently updated first. Small: no content."""
        ...

    async def get_blog(self, blog_id: uuid.UUID) -> Blog | None:
        """The full blog, with its images ordered by section. None if it doesn't exist."""
        ...

    async def create_blog(self, topic: str, options: BlogOptions) -> Blog:
        """A new blog with status `researching`; the title starts as the topic."""
        ...

    async def update_blog(
        self,
        blog_id: uuid.UUID,
        patch: BlogPatch,
        *,
        expected_status: BlogStatus | None = None,
    ) -> Blog:
        """Change the given fields and bump updated_at, in one statement.

        expected_status: only update if the blog is currently in this status
        ("compare-and-set"). Stops a double-click from starting two jobs.

        Raises BlogNotFoundError if the blog doesn't exist, and BlogStateConflictError
        if it exists but is in another status. Nothing is changed in either case.
        """
        ...

    async def add_image(self, blog_id: uuid.UUID, image: NewBlogImage) -> BlogImage:
        """Save an image *record* (the file goes to MediaStorage) and bump updated_at.

        Raises BlogNotFoundError if the blog doesn't exist.
        """
        ...

    async def delete_blog(self, blog_id: uuid.UUID) -> bool:
        """Delete the blog and its image records. False if it didn't exist.

        Image *files* are not touched: the caller removes them via MediaStorage.
        """
        ...

    async def close(self) -> None:
        """Release connections (called on app shutdown)."""
        ...

"""SQL implementation of BlogRepository (SQLAlchemy, any SQL database).

Like the chat repository, each method opens its own short session, because the blog runner
works in a background task that outlives any HTTP request.

Pydantic <-> JSON conversion happens ONLY here: the rest of the app sees Outline, Source,
Evaluation objects; the database sees plain JSON.
"""

import uuid
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.blog.domain import (
    BLOG_TITLE_MAX_LENGTH,
    Blog,
    BlogDraft,
    BlogImage,
    BlogNotFoundError,
    BlogOptions,
    BlogPatch,
    BlogStateConflictError,
    BlogStatus,
    BlogSummary,
    Evaluation,
    NewBlogImage,
    Outline,
    Source,
)
from app.db.models import BlogImageRow, BlogRow, as_utc, utcnow
from app.db.session import create_sessionmaker

_PATCHABLE = frozenset(BlogPatch.__annotations__)


def _to_image(row: BlogImageRow) -> BlogImage:
    return BlogImage(
        id=row.id,
        blog_id=row.blog_id,
        section_index=row.section_index,
        prompt=row.prompt,
        alt_text=row.alt_text,
        storage_key=row.storage_key,
        created_at=as_utc(row.created_at),
    )


def _to_blog(row: BlogRow, images: list[BlogImage]) -> Blog:
    # model_validate checks the stored JSON on the way out, so bad data fails loudly here
    # instead of reaching the LLM or the UI.
    return Blog(
        id=row.id,
        topic=row.topic,
        title=row.title,
        status=row.status,
        stage=row.stage,
        options=BlogOptions.model_validate(row.options),
        outline=Outline.model_validate(row.outline) if row.outline is not None else None,
        sources=[Source.model_validate(s) for s in row.sources or []],
        content_md=row.content_md,
        draft=BlogDraft.model_validate(row.draft) if row.draft is not None else None,
        evaluation=(
            Evaluation.model_validate(row.evaluation) if row.evaluation is not None else None
        ),
        revision_count=row.revision_count,
        error=row.error,
        created_at=as_utc(row.created_at),
        updated_at=as_utc(row.updated_at),
        images=images,
    )


def _to_columns(patch: BlogPatch) -> dict[str, Any]:
    """Turn a BlogPatch into column values (Pydantic objects -> plain JSON)."""
    unknown = set(patch) - _PATCHABLE
    if unknown:
        raise ValueError(f"Cannot update blog fields: {sorted(unknown)}")
    values: dict[str, Any] = dict(patch)
    if "outline" in patch:
        outline = patch["outline"]
        values["outline"] = outline.model_dump(mode="json") if outline is not None else None
    if "sources" in patch:
        values["sources"] = [s.model_dump(mode="json") for s in patch["sources"]]
    if "draft" in patch:
        draft = patch["draft"]
        values["draft"] = draft.model_dump(mode="json") if draft is not None else None
    if "evaluation" in patch:
        evaluation = patch["evaluation"]
        values["evaluation"] = (
            evaluation.model_dump(mode="json") if evaluation is not None else None
        )
    return values


class SqlBlogRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._sessions = create_sessionmaker(engine)

    async def list_blogs(self) -> list[BlogSummary]:
        async with self._sessions() as session:
            # Select only the small columns: the list never loads content_md.
            rows = await session.execute(
                select(
                    BlogRow.id, BlogRow.topic, BlogRow.title, BlogRow.status, BlogRow.updated_at
                ).order_by(BlogRow.updated_at.desc())
            )
            return [
                BlogSummary(
                    id=r.id,
                    topic=r.topic,
                    title=r.title,
                    status=r.status,
                    updated_at=as_utc(r.updated_at),
                )
                for r in rows
            ]

    async def get_blog(self, blog_id: uuid.UUID) -> Blog | None:
        async with self._sessions() as session:
            row = await session.get(BlogRow, blog_id)
            if row is None:
                return None
            # A second simple query instead of an ORM relationship: easy to read, and it
            # maps straight onto the dataclass.
            image_rows = await session.scalars(
                select(BlogImageRow)
                .where(BlogImageRow.blog_id == blog_id)
                .order_by(BlogImageRow.section_index, BlogImageRow.created_at)
            )
            return _to_blog(row, [_to_image(i) for i in image_rows])

    async def create_blog(self, topic: str, options: BlogOptions) -> Blog:
        now = utcnow()
        row = BlogRow(
            id=uuid.uuid4(),
            topic=topic,
            title=topic[:BLOG_TITLE_MAX_LENGTH],
            status=BlogStatus.RESEARCHING,
            stage=None,
            options=options.model_dump(mode="json"),
            outline=None,
            sources=None,
            content_md="",
            draft=None,
            evaluation=None,
            revision_count=0,
            error=None,
            created_at=now,
            updated_at=now,
        )
        async with self._sessions() as session, session.begin():
            session.add(row)
        return _to_blog(row, [])

    async def update_blog(
        self,
        blog_id: uuid.UUID,
        patch: BlogPatch,
        *,
        expected_status: BlogStatus | None = None,
    ) -> Blog:
        values = _to_columns(patch)
        values["updated_at"] = utcnow()
        statement = update(BlogRow).where(BlogRow.id == blog_id)
        if expected_status is not None:
            # Compare-and-set: the status check and the change happen in ONE statement,
            # so two concurrent requests can't both win. Plain UPDATE ... WHERE: portable.
            statement = statement.where(BlogRow.status == expected_status)

        async with self._sessions() as session, session.begin():
            result = cast(CursorResult[Any], await session.execute(statement.values(**values)))
            if result.rowcount == 0:
                current = await session.scalar(select(BlogRow.status).where(BlogRow.id == blog_id))
                if current is None:
                    raise BlogNotFoundError(blog_id)
                assert expected_status is not None  # only a status mismatch gets here
                raise BlogStateConflictError(blog_id, expected_status, current)

        blog = await self.get_blog(blog_id)
        if blog is None:  # deleted between the update and the read
            raise BlogNotFoundError(blog_id)
        return blog

    async def add_image(self, blog_id: uuid.UUID, image: NewBlogImage) -> BlogImage:
        async with self._sessions() as session, session.begin():
            blog = await session.get(BlogRow, blog_id)
            if blog is None:
                raise BlogNotFoundError(blog_id)
            now = utcnow()
            row = BlogImageRow(
                id=uuid.uuid4(),
                blog_id=blog_id,
                section_index=image.section_index,
                prompt=image.prompt,
                alt_text=image.alt_text,
                storage_key=image.storage_key,
                created_at=now,
            )
            session.add(row)
            blog.updated_at = now
        return _to_image(row)

    async def delete_blog(self, blog_id: uuid.UUID) -> bool:
        async with self._sessions() as session, session.begin():
            row = await session.get(BlogRow, blog_id)
            if row is None:
                return False
            # Explicit delete as well as ON DELETE CASCADE: same behaviour on every database.
            await session.execute(delete(BlogImageRow).where(BlogImageRow.blog_id == blog_id))
            await session.delete(row)
        return True

    async def close(self) -> None:
        await self._engine.dispose()

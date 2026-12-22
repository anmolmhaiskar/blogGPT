"""BlogRepository tests. They run once per database (SQLite, + Postgres if TEST_DATABASE_URL)."""

import asyncio
import uuid

import pytest

from app.blog.domain import (
    BlogDraft,
    BlogNotFoundError,
    BlogOptions,
    BlogPatch,
    BlogStateConflictError,
    BlogStatus,
    Evaluation,
    EvaluationFix,
    NewBlogImage,
    Outline,
    OutlineSection,
    Source,
    WrittenSection,
)
from app.db.repositories.blog_sql import SqlBlogRepository

OPTIONS = BlogOptions(tone="casual", audience="beginners", length="short", keywords=["vectors"])

OUTLINE = Outline(
    title="How vector databases work",
    sections=[
        OutlineSection(
            heading="What is a vector?", key_points=["numbers"], source_ids=[1], image_prompt="x"
        ),
        OutlineSection(heading="Searching", key_points=["nearest neighbours"], source_ids=[2]),
    ],
)
SOURCES = [
    Source(id=1, title="Intro", url="https://a.example", snippet="vectors are lists"),
    Source(id=2, title="ANN", url="https://b.example"),
]
EVALUATION = Evaluation(
    accuracy=8,
    structure=9,
    tone_fit=7,
    readability=8,
    seo=6,
    length_fit=9,
    overall=7.8,
    summary="Solid",
    fixes=[EvaluationFix(section_index=1, problem="vague", instruction="add an example")],
)


def _image(section: int, blog_id: uuid.UUID) -> NewBlogImage:
    return NewBlogImage(
        section_index=section,
        prompt=f"picture {section}",
        alt_text=f"alt {section}",
        storage_key=f"blogs/{blog_id}/{uuid.uuid4()}.png",
    )


async def test_create_sets_defaults(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("Vector DBs", OPTIONS)

    assert blog.status is BlogStatus.RESEARCHING
    assert blog.title == "Vector DBs"
    assert blog.options == OPTIONS
    assert (blog.outline, blog.evaluation, blog.stage, blog.error) == (None, None, None, None)
    assert (blog.sources, blog.content_md, blog.revision_count, blog.images) == ([], "", 0, [])
    assert blog.created_at.tzinfo is not None
    assert await blog_repo.get_blog(blog.id) == blog


async def test_list_is_newest_first_and_small(blog_repo: SqlBlogRepository) -> None:
    first = await blog_repo.create_blog("first", OPTIONS)
    second = await blog_repo.create_blog("second", OPTIONS)
    await asyncio.sleep(0.001)
    await blog_repo.update_blog(first.id, {"content_md": "x" * 10_000})

    summaries = await blog_repo.list_blogs()

    assert [s.id for s in summaries] == [first.id, second.id]  # first was updated last
    assert not hasattr(summaries[0], "content_md")


async def test_json_fields_round_trip(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    await asyncio.sleep(0.001)

    updated = await blog_repo.update_blog(
        blog.id,
        {
            "title": OUTLINE.title,
            "outline": OUTLINE,
            "sources": SOURCES,
            "evaluation": EVALUATION,
            "revision_count": 1,
            "stage": "outlining",
        },
    )

    # The same Pydantic objects come back out of JSON columns.
    assert updated.outline == OUTLINE
    assert updated.sources == SOURCES
    assert updated.evaluation == EVALUATION
    assert (updated.title, updated.revision_count, updated.stage) == (OUTLINE.title, 1, "outlining")
    assert updated.updated_at > blog.updated_at
    assert await blog_repo.get_blog(blog.id) == updated


async def test_draft_round_trips_in_review(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    assert blog.draft is None
    draft = BlogDraft(
        title="T",
        intro="Hi.",
        sections=[WrittenSection(heading="A", body="Body [1].")],
        conclusion="Bye.",
    )

    updated = await blog_repo.update_blog(
        blog.id, {"draft": draft, "status": BlogStatus.AWAITING_REVIEW}
    )

    assert updated.draft == draft
    assert updated.status is BlogStatus.AWAITING_REVIEW
    assert await blog_repo.get_blog(blog.id) == updated
    cleared = await blog_repo.update_blog(blog.id, {"draft": None})
    assert cleared.draft is None


async def test_fields_can_be_cleared_back_to_none(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    await blog_repo.update_blog(blog.id, {"evaluation": EVALUATION, "error": "boom"})
    cleared = await blog_repo.update_blog(blog.id, {"evaluation": None, "error": None})
    assert (cleared.evaluation, cleared.error) == (None, None)


async def test_compare_and_set_succeeds_in_expected_status(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    await blog_repo.update_blog(blog.id, {"status": BlogStatus.AWAITING_APPROVAL})

    approved = await blog_repo.update_blog(
        blog.id, {"status": BlogStatus.WRITING}, expected_status=BlogStatus.AWAITING_APPROVAL
    )
    assert approved.status is BlogStatus.WRITING


async def test_compare_and_set_rejects_a_second_approval(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    await blog_repo.update_blog(blog.id, {"status": BlogStatus.AWAITING_APPROVAL})
    approve: BlogPatch = {"status": BlogStatus.WRITING, "stage": "writing"}
    await blog_repo.update_blog(blog.id, approve, expected_status=BlogStatus.AWAITING_APPROVAL)
    before = await blog_repo.get_blog(blog.id)

    with pytest.raises(BlogStateConflictError) as info:
        await blog_repo.update_blog(
            blog.id, {"stage": "again"}, expected_status=BlogStatus.AWAITING_APPROVAL
        )

    assert info.value.actual is BlogStatus.WRITING
    assert await blog_repo.get_blog(blog.id) == before  # nothing changed


async def test_unknown_blog(blog_repo: SqlBlogRepository) -> None:
    missing = uuid.uuid4()
    assert await blog_repo.get_blog(missing) is None
    with pytest.raises(BlogNotFoundError):
        await blog_repo.update_blog(missing, {"stage": "x"})
    with pytest.raises(BlogNotFoundError):
        await blog_repo.update_blog(missing, {"stage": "x"}, expected_status=BlogStatus.DONE)
    with pytest.raises(BlogNotFoundError):
        await blog_repo.add_image(missing, _image(0, missing))
    assert await blog_repo.delete_blog(missing) is False


async def test_unknown_patch_field_is_refused(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    with pytest.raises(ValueError, match="id"):
        await blog_repo.update_blog(blog.id, {"id": uuid.uuid4()})  # type: ignore[typeddict-unknown-key]


async def test_images_come_back_in_section_order(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    second = await blog_repo.add_image(blog.id, _image(2, blog.id))
    first = await blog_repo.add_image(blog.id, _image(0, blog.id))

    loaded = await blog_repo.get_blog(blog.id)

    assert loaded is not None
    assert loaded.images == [first, second]
    assert loaded.updated_at > blog.updated_at  # adding an image counts as a change


async def test_delete_removes_blog_and_image_rows(blog_repo: SqlBlogRepository) -> None:
    blog = await blog_repo.create_blog("topic", OPTIONS)
    other = await blog_repo.create_blog("other", OPTIONS)
    await blog_repo.add_image(blog.id, _image(0, blog.id))
    await blog_repo.add_image(other.id, _image(0, other.id))

    assert await blog_repo.delete_blog(blog.id) is True

    assert await blog_repo.get_blog(blog.id) is None
    remaining = await blog_repo.get_blog(other.id)
    assert remaining is not None
    assert len(remaining.images) == 1  # other blogs are untouched

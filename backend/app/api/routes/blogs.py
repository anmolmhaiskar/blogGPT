"""Blog endpoints (mounted under /api). Thin: parse → call service → shape response.

Slow work (research, writing, edits) runs in the background: those endpoints answer
202 Accepted straight away, and the UI polls GET /blogs/{id} for `status` and `stage`.
"""

import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import BlogRepositoryDep, BlogRunnerDep, MediaDep
from app.blog.domain import Outline
from app.schemas.blog import BlogOut, BlogSummaryOut, CreateBlogIn, ReviewIn
from app.services import blogs as service

router = APIRouter(prefix="/blogs", tags=["blogs"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_blog(
    body: CreateBlogIn, repo: BlogRepositoryDep, runner: BlogRunnerDep, media: MediaDep
) -> BlogOut:
    """Start a blog: research runs in the background (status `researching`)."""
    return BlogOut.from_blog(
        await service.create_blog(repo, runner, body.topic, body.options), media.url_for
    )


@router.get("")
async def list_blogs(repo: BlogRepositoryDep) -> list[BlogSummaryOut]:
    """All blogs, most recently updated first. Small (no content)."""
    return [BlogSummaryOut.model_validate(b) for b in await service.list_blogs(repo)]


@router.get("/{blog_id}")
async def get_blog(blog_id: uuid.UUID, repo: BlogRepositoryDep, media: MediaDep) -> BlogOut:
    """The full blog. Poll this while `status` is `researching` or `writing`."""
    return BlogOut.from_blog(await service.get_blog(repo, blog_id), media.url_for)


@router.put("/{blog_id}/outline")
async def update_outline(
    blog_id: uuid.UUID, body: Outline, repo: BlogRepositoryDep, media: MediaDep
) -> BlogOut:
    """Save the author's outline edits (only while `awaiting_approval`)."""
    return BlogOut.from_blog(await service.update_outline(repo, blog_id, body), media.url_for)


@router.post("/{blog_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def approve_outline(
    blog_id: uuid.UUID, repo: BlogRepositoryDep, runner: BlogRunnerDep, media: MediaDep
) -> BlogOut:
    """Approve the outline: writing starts in the background (status `writing`)."""
    return BlogOut.from_blog(await service.approve_outline(repo, runner, blog_id), media.url_for)


@router.post("/{blog_id}/review")
async def review_blog(
    blog_id: uuid.UUID,
    body: ReviewIn,
    response: Response,
    repo: BlogRepositoryDep,
    runner: BlogRunnerDep,
    media: MediaDep,
) -> BlogOut:
    """Review the whole blog: `approve` finishes it (200); `edit` / `reject` rewrite it in
    the background (202)."""
    blog = await service.review(repo, runner, blog_id, body.action, body.instructions)
    if body.action != "approve":
        response.status_code = status.HTTP_202_ACCEPTED
    return BlogOut.from_blog(blog, media.url_for)


@router.post("/{blog_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_blog(
    blog_id: uuid.UUID, repo: BlogRepositoryDep, runner: BlogRunnerDep, media: MediaDep
) -> BlogOut:
    """Restart a `failed` blog from the last step that worked."""
    return BlogOut.from_blog(await service.retry(repo, runner, blog_id), media.url_for)


@router.delete("/{blog_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_blog(
    blog_id: uuid.UUID, repo: BlogRepositoryDep, runner: BlogRunnerDep, media: MediaDep
) -> None:
    """Delete the blog (stopping its job, if any) and its media files."""
    await service.delete_blog(repo, runner, media, blog_id)

"""Blog API + background runner, end to end: HTTP → service → runner → repository (SQLite).

The AI and the web search are fakes, so this is fast, free and deterministic. Tests call
`runner.wait_idle()` to let background jobs finish instead of sleeping.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response

from app.api.deps import get_blog_repository, get_blog_runner, get_media
from app.blog.deps import ImageDeps, ResearchDeps, WritingDeps
from app.blog.domain import (
    BlogDraft,
    BlogOptions,
    BlogStatus,
    Outline,
    OutlineSection,
    WrittenSection,
)
from app.blog.runner import EDIT_INTERRUPTED, GENERIC_ERROR, INTERRUPTED, BlogRunner
from app.blog.schemas import (
    EditDraft,
    EditPlanDraft,
    OutlineDraft,
    OutlineSectionDraft,
    SearchPlan,
    SearchQuery,
)
from app.blog.writing import MAX_EDIT_ROUNDS, MAX_INSTRUCTION_CHARS
from app.core.config import Settings
from app.db.repositories.blog_sql import SqlBlogRepository
from app.main import create_app
from app.storage.media import LocalMediaStorage
from tests.fakes import (
    TINY_PNG,
    FakeImageClient,
    FakeSearchClient,
    FakeStructuredLLM,
    FakeWriterFactory,
    PromptAwareChatModel,
)

TOPIC = "How vector databases work"

PLAN = SearchPlan(queries=[SearchQuery(text="what is a vector database")])
SEARCH_RESULTS = {
    "results": [
        {"url": "https://a.example/intro", "score": 0.9, "title": "Intro", "content": "vectors"},
        {"url": "https://b.example/ann", "score": 0.8, "title": "ANN", "content": "neighbours"},
    ]
}
OUTLINE_DRAFT = OutlineDraft(
    title="Vector Databases, Simply",
    sections=[
        OutlineSectionDraft(heading="What a vector is", key_points=["numbers"], source_ids=[1]),
        OutlineSectionDraft(
            heading="How search works",
            key_points=["neighbours"],
            source_ids=[2],
            image_prompt="dots clustering by meaning",  # kept only when images are on
        ),
        OutlineSectionDraft(heading="Where they are used", key_points=["RAG apps"]),
    ],
)

S1, S2, S3 = (f"You are writing section {n}:" for n in (1, 2, 3))
EDIT_MARK = "Change requested:"
WRITER_RULES: list[tuple[str, Any]] = [
    (EDIT_MARK, "Shorter now [2]."),  # edits first: an edit prompt also names its section
    ("You write the introduction", "Ever wondered how search finds meaning?"),
    ("You write the conclusion", "Vectors make meaning searchable."),
    (S1, "A vector is a list of numbers [1]."),
    (S2, "Search finds the nearest neighbours [2].\n\n[[IMAGE: dots pulled toward a query dot]]"),
    (S3, "They power RAG apps."),
]
EDIT_PLAN = EditPlanDraft(edits=[EditDraft(target="section 2", instruction="make it shorter")])


class GatedSearch(FakeSearchClient):
    """A search that waits until the test opens the gate: keeps a job running on purpose."""

    def __init__(self) -> None:
        super().__init__(SEARCH_RESULTS)
        self.gate = asyncio.Event()

    async def search(self, query: str, **kwargs: Any) -> dict[str, Any]:
        await self.gate.wait()
        return await super().search(query, **kwargs)


@dataclass
class Env:
    client: AsyncClient
    runner: BlogRunner
    repo: SqlBlogRepository
    search: FakeSearchClient
    writer: PromptAwareChatModel
    planner: FakeStructuredLLM
    images: FakeImageClient
    media_dir: Path

    async def create(self, **options: Any) -> str:
        response = await self.client.post(
            "/api/blogs", json={"topic": TOPIC, "options": {"length": "short", **options}}
        )
        assert response.status_code == 202, response.text
        return str(response.json()["id"])

    async def get(self, blog_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/api/blogs/{blog_id}")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def settled(self, blog_id: str) -> dict[str, Any]:
        await self.runner.wait_idle()
        return await self.get(blog_id)

    async def approve(self, blog_id: str) -> Response:
        return await self.client.post(f"/api/blogs/{blog_id}/approve")

    async def review(self, blog_id: str, action: str, instructions: str = "") -> Response:
        return await self.client.post(
            f"/api/blogs/{blog_id}/review", json={"action": action, "instructions": instructions}
        )

    async def ready_for_review(self) -> str:
        blog_id = await self.create()
        await self.runner.wait_idle()
        assert (await self.approve(blog_id)).status_code == 202
        assert (await self.settled(blog_id))["status"] == "awaiting_review"
        return blog_id


EnvFactory = Callable[..., Env]


@pytest.fixture
async def make_env(
    sqlite_blog_repo: SqlBlogRepository, tmp_path: Path
) -> AsyncIterator[EnvFactory]:
    runners: list[BlogRunner] = []
    media_dir = tmp_path / "media"

    def factory(
        *,
        search: FakeSearchClient | None = None,
        writer_rules: list[tuple[str, Any]] | None = None,
        writer_slow: dict[str, float] | None = None,
        planner: FakeStructuredLLM | None = None,
        configured: bool = True,
        images: FakeImageClient | None = None,
        images_configured: bool = True,
        max_jobs: int = 3,
    ) -> Env:
        images = images or FakeImageClient()
        media = LocalMediaStorage(media_dir)
        search = search or FakeSearchClient(SEARCH_RESULTS)
        writer = PromptAwareChatModel(
            rules=WRITER_RULES if writer_rules is None else writer_rules, slow=writer_slow or {}
        )
        planner = planner or FakeStructuredLLM({EditPlanDraft: [EDIT_PLAN]})
        research = ResearchDeps(
            llm=FakeStructuredLLM({SearchPlan: [PLAN], OutlineDraft: [OUTLINE_DRAFT]}),
            search=search,
        )
        writing = WritingDeps(llm=planner, make_writer=FakeWriterFactory(writer))
        runner = BlogRunner(
            sqlite_blog_repo,
            research=research if configured else None,
            writing=writing if configured else None,
            images=ImageDeps(client=images) if configured and images_configured else None,
            media=media,
            max_jobs=max_jobs,
        )
        runners.append(runner)
        # The app serves /media/blogs from settings.media_dir: this test's own folder.
        app = create_app(Settings(_env_file=None, media_dir=media_dir))  # type: ignore[call-arg]
        app.dependency_overrides[get_blog_repository] = lambda: sqlite_blog_repo
        app.dependency_overrides[get_blog_runner] = lambda: runner
        app.dependency_overrides[get_media] = lambda: media
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        return Env(client, runner, sqlite_blog_repo, search, writer, planner, images, media_dir)

    yield factory
    for runner in runners:
        await runner.shutdown()


# ---------------------------------------------------------------------------
# The whole flow
# ---------------------------------------------------------------------------


async def test_full_flow_create_research_edit_outline_write_and_approve(
    make_env: EnvFactory,
) -> None:
    env = make_env()

    created = await env.client.post(
        "/api/blogs", json={"topic": f"  {TOPIC}  ", "options": {"audience": "beginners"}}
    )
    assert created.status_code == 202
    blog = created.json()
    assert (blog["status"], blog["topic"], blog["options"]["audience"]) == (
        "researching",
        TOPIC,
        "beginners",
    )
    assert "draft" not in blog  # internal

    blog = await env.settled(blog["id"])
    assert blog["status"] == "awaiting_approval"
    assert blog["title"] == "Vector Databases, Simply"
    assert [s["heading"] for s in blog["outline"]["sections"]] == [
        "What a vector is",
        "How search works",
        "Where they are used",
    ]
    assert [s["id"] for s in blog["sources"]] == [1, 2]
    assert (blog["stage"], blog["error"]) == (None, None)

    # The author edits the outline: new title, drops a section, cites an unknown source.
    outline = blog["outline"]
    outline["title"] = "Vectors 101"
    outline["sections"] = outline["sections"][:2]
    outline["sections"][0]["source_ids"] = [1, 99, 1]
    saved = await env.client.put(f"/api/blogs/{blog['id']}/outline", json=outline)
    assert saved.status_code == 200
    assert saved.json()["title"] == "Vectors 101"
    assert saved.json()["outline"]["sections"][0]["source_ids"] == [1]  # unknown + dupes gone

    approved = await env.approve(blog["id"])
    assert (approved.status_code, approved.json()["status"]) == (202, "writing")

    blog = await env.settled(blog["id"])
    assert blog["status"] == "awaiting_review"
    content = blog["content_md"]
    assert content.startswith("# Vectors 101\n")
    assert "## What a vector is" in content and "## How search works" in content
    assert "Where they are used" not in content  # the dropped section isn't written
    assert "[[1]](https://a.example/intro)" in content
    assert "## References" in content
    assert (blog["revision_count"], blog["edits_left"], blog["stage"]) == (0, MAX_EDIT_ROUNDS, None)

    done = await env.review(blog["id"], "approve")
    assert (done.status_code, done.json()["status"]) == (200, "done")
    assert done.json()["content_md"] == content

    listed = (await env.client.get("/api/blogs")).json()
    assert [(b["id"], b["status"], b["title"]) for b in listed] == [
        (blog["id"], "done", "Vectors 101")
    ]


async def test_edit_rewrites_only_the_targeted_section(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.ready_for_review()
    before = (await env.get(blog_id))["content_md"]

    response = await env.review(blog_id, "edit", "make section 2 shorter")
    assert (response.status_code, response.json()["status"]) == (202, "writing")

    blog = await env.settled(blog_id)
    assert blog["status"] == "awaiting_review"
    assert (blog["revision_count"], blog["edits_left"]) == (1, MAX_EDIT_ROUNDS - 1)
    assert "Shorter now" in blog["content_md"]
    assert "Search finds the nearest neighbours" not in blog["content_md"]
    assert "A vector is a list of numbers" in blog["content_md"]  # untouched
    assert blog["content_md"] != before
    planner_prompts = env.planner.prompts[EditPlanDraft]
    assert "make section 2 shorter" in "\n".join(str(m.content) for m in planner_prompts[-1])


async def test_reject_rewrites_everything_with_the_reason(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.ready_for_review()

    response = await env.review(blog_id, "reject", "too technical")
    assert response.status_code == 202

    blog = await env.settled(blog_id)
    assert (blog["status"], blog["revision_count"]) == ("awaiting_review", 1)
    # Every writer call of the rewrite (3 sections + intro + conclusion) saw the reason.
    assert len(env.writer.texts('said: "too technical"')) == 5


async def test_progress_is_saved_while_writing(make_env: EnvFactory) -> None:
    env = make_env(writer_slow={S1: 1.0})
    blog_id = await env.create()
    await env.runner.wait_idle()
    await env.approve(blog_id)

    stages = set()
    for _ in range(200):  # poll like the UI does, until sections 2 and 3 are done
        stages.add((await env.get(blog_id))["stage"])
        if "writing_sections:2/3" in stages:
            break
        await asyncio.sleep(0.01)

    assert "writing_sections:2/3" in stages
    assert (await env.settled(blog_id))["stage"] is None


# ---------------------------------------------------------------------------
# Limits, validation and conflicts
# ---------------------------------------------------------------------------


async def test_edit_limit(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.ready_for_review()
    await env.repo.update_blog(uuid.UUID(blog_id), {"revision_count": MAX_EDIT_ROUNDS})

    for action in ("edit", "reject"):
        refused = await env.review(blog_id, action, "again")
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "conflict"
        assert "Approve it or delete it" in refused.json()["error"]["message"]
    assert (await env.get(blog_id))["edits_left"] == 0
    assert (await env.review(blog_id, "approve")).status_code == 200  # approving still works


@pytest.mark.parametrize(
    ("path_suffix", "payload"),
    [
        ("review", {"action": "edit"}),
        ("review", {"action": "reject", "instructions": "   "}),
        ("review", {"action": "edit", "instructions": "x" * (MAX_INSTRUCTION_CHARS + 1)}),
        ("review", {"action": "publish"}),
    ],
)
async def test_bad_review_requests(
    make_env: EnvFactory, path_suffix: str, payload: dict[str, Any]
) -> None:
    env = make_env()
    blog_id = await env.ready_for_review()
    response = await env.client.post(f"/api/blogs/{blog_id}/{path_suffix}", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert (await env.get(blog_id))["status"] == "awaiting_review"  # nothing started


@pytest.mark.parametrize(
    "payload",
    [
        {"topic": "ab"},
        {"topic": "x" * 301},
        {"topic": TOPIC, "options": {"length": "huge"}},
        {"topic": TOPIC, "options": {"format": "poem"}},
        {"topic": TOPIC, "options": {"keywords": ["k"] * 11}},
    ],
)
async def test_bad_create_requests(make_env: EnvFactory, payload: dict[str, Any]) -> None:
    env = make_env()
    response = await env.client.post("/api/blogs", json=payload)
    assert response.status_code == 422
    assert await env.repo.list_blogs() == []


async def test_bad_outline_is_refused(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.create()
    await env.runner.wait_idle()
    too_many = {"title": "T", "sections": [{"heading": f"S{i}"} for i in range(13)]}
    for outline in ({"title": "T", "sections": []}, too_many, {"title": "", "sections": [{}]}):
        response = await env.client.put(f"/api/blogs/{blog_id}/outline", json=outline)
        assert response.status_code == 422


async def test_transitions_out_of_order_are_conflicts(make_env: EnvFactory) -> None:
    env = make_env(writer_slow={S1: 0.2})
    blog_id = await env.create()
    await env.runner.wait_idle()
    outline = (await env.get(blog_id))["outline"]

    assert (await env.review(blog_id, "approve")).status_code == 409  # not written yet
    assert (await env.approve(blog_id)).status_code == 202
    second = await env.approve(blog_id)  # double click
    assert second.status_code == 409
    assert second.json()["error"]["message"] == (
        "This blog is writing, so it can't be approved right now."
    )
    assert (await env.review(blog_id, "edit", "shorter")).status_code == 409  # still writing
    put = await env.client.put(f"/api/blogs/{blog_id}/outline", json=outline)
    assert put.status_code == 409  # outline is locked once writing starts
    assert (await env.client.post(f"/api/blogs/{blog_id}/retry")).status_code == 409

    await env.runner.wait_idle()
    assert (await env.review(blog_id, "approve")).status_code == 200
    assert (await env.review(blog_id, "approve")).status_code == 409  # already done


async def test_unknown_blog_is_404_everywhere(make_env: EnvFactory) -> None:
    env = make_env()
    missing = uuid.uuid4()
    outline = {"title": "T", "sections": [{"heading": "S"}]}
    responses = [
        await env.client.get(f"/api/blogs/{missing}"),
        await env.client.put(f"/api/blogs/{missing}/outline", json=outline),
        await env.approve(str(missing)),
        await env.review(str(missing), "approve"),
        await env.review(str(missing), "edit", "shorter"),
        await env.client.post(f"/api/blogs/{missing}/retry"),
        await env.client.delete(f"/api/blogs/{missing}"),
    ]
    assert [r.status_code for r in responses] == [404] * len(responses)
    assert {r.json()["error"]["message"] for r in responses} == {"Blog not found."}
    assert (await env.client.get("/api/blogs/not-a-uuid")).status_code == 422


async def test_without_keys_reads_work_but_ai_work_is_refused(make_env: EnvFactory) -> None:
    env = make_env(configured=False)
    existing = await env.repo.create_blog(TOPIC, BlogOptions())

    created = await env.client.post("/api/blogs", json={"topic": TOPIC})
    assert created.status_code == 503
    assert "OPENAI_API_KEY" in created.json()["error"]["message"]
    assert len((await env.client.get("/api/blogs")).json()) == 1
    assert (await env.get(str(existing.id)))["status"] == "researching"
    await env.repo.update_blog(existing.id, {"status": BlogStatus.AWAITING_APPROVAL})
    assert (await env.approve(str(existing.id))).status_code == 503
    assert (await env.get(str(existing.id)))["status"] == "awaiting_approval"  # unchanged


async def test_too_many_jobs_at_once(make_env: EnvFactory) -> None:
    search = GatedSearch()
    env = make_env(search=search, max_jobs=1)
    first = await env.create()

    response = await env.client.post("/api/blogs", json={"topic": TOPIC})
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_requests"
    assert len(await env.repo.list_blogs()) == 1  # the refused blog was never created

    search.gate.set()
    assert (await env.settled(first))["status"] == "awaiting_approval"
    await env.create()  # room again


# ---------------------------------------------------------------------------
# Failures and recovery
# ---------------------------------------------------------------------------


async def test_research_failure_then_retry(make_env: EnvFactory) -> None:
    search = FakeSearchClient(SEARCH_RESULTS, fail=True)
    env = make_env(search=search)
    blog_id = await env.create()

    blog = await env.settled(blog_id)
    assert blog["status"] == "failed"
    assert blog["error"] and "tavily" not in blog["error"].lower()  # safe message only

    search.fail = False
    retried = await env.client.post(f"/api/blogs/{blog_id}/retry")
    assert (retried.status_code, retried.json()["status"], retried.json()["error"]) == (
        202,
        "researching",
        None,
    )
    assert (await env.settled(blog_id))["status"] == "awaiting_approval"


async def test_first_draft_failure_then_retry_writes_again(make_env: EnvFactory) -> None:
    env = make_env(writer_rules=[(S2, RuntimeError("secret internal detail")), *WRITER_RULES])
    blog_id = await env.create()
    await env.runner.wait_idle()
    await env.approve(blog_id)

    blog = await env.settled(blog_id)
    assert blog["status"] == "failed"
    assert "secret internal detail" not in blog["error"]

    env.writer.rules = WRITER_RULES
    retried = await env.client.post(f"/api/blogs/{blog_id}/retry")
    assert (retried.status_code, retried.json()["status"]) == (202, "writing")  # outline kept
    assert (await env.settled(blog_id))["status"] == "awaiting_review"


async def test_failed_edit_keeps_the_previous_draft(make_env: EnvFactory) -> None:
    planner = FakeStructuredLLM({EditPlanDraft: [RuntimeError("planner down")]})
    env = make_env(planner=planner)
    blog_id = await env.ready_for_review()
    before = await env.get(blog_id)

    await env.review(blog_id, "edit", "make section 2 shorter")
    blog = await env.settled(blog_id)

    assert blog["status"] == "awaiting_review"  # not failed: the draft is still good
    assert blog["content_md"] == before["content_md"]
    assert blog["revision_count"] == 0  # a failed change doesn't use up an edit
    assert blog["error"].startswith("Your change couldn't be applied:")
    assert "planner down" not in blog["error"]

    env.planner.replies[EditPlanDraft] = [EDIT_PLAN]
    await env.review(blog_id, "edit", "make section 2 shorter")
    blog = await env.settled(blog_id)
    assert (blog["error"], blog["revision_count"]) == (None, 1)  # cleared by the next success


async def test_unexpected_crash_gives_a_generic_message(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.create()
    await env.runner.wait_idle()
    await env.approve(blog_id)
    # Not a WritingError: a bug, e.g. the assembler blowing up.
    original = env.repo.update_blog
    calls = {"n": 0}

    async def flaky_update(*args: Any, **kwargs: Any) -> Any:
        patch = args[1] if len(args) > 1 else kwargs["patch"]
        if "draft" in patch and calls["n"] == 0:
            calls["n"] += 1
            raise ValueError("boom")
        return await original(*args, **kwargs)

    env.repo.update_blog = flaky_update  # type: ignore[method-assign]
    blog = await env.settled(blog_id)
    assert (blog["status"], blog["error"]) == ("failed", GENERIC_ERROR)


async def test_delete_stops_a_running_job(make_env: EnvFactory, tmp_path: Path) -> None:
    search = GatedSearch()
    env = make_env(search=search)
    blog_id = await env.create()
    media_file = env.media_dir / "blogs" / blog_id / "x.png"
    media_file.parent.mkdir(parents=True)
    media_file.write_bytes(b"png")
    assert env.runner.is_running(uuid.UUID(blog_id))

    response = await env.client.delete(f"/api/blogs/{blog_id}")

    assert response.status_code == 204
    assert not env.runner.is_running(uuid.UUID(blog_id))
    assert (await env.client.get(f"/api/blogs/{blog_id}")).status_code == 404
    assert not media_file.exists()
    search.gate.set()
    await env.runner.wait_idle()
    assert search.queries == []  # the job never got to search


async def test_shutdown_then_recover_after_restart(make_env: EnvFactory) -> None:
    search = GatedSearch()
    env = make_env(search=search)
    stuck_research = uuid.UUID(await env.create())
    await env.runner.shutdown()  # server stops mid-research
    assert (await env.get(str(stuck_research)))["status"] == "researching"

    stuck_revision = await env.repo.create_blog(TOPIC, BlogOptions())
    await env.repo.update_blog(
        stuck_revision.id,
        {
            "status": BlogStatus.WRITING,
            "outline": Outline(title="T", sections=[OutlineSection(heading="A")]),
            "draft": BlogDraft(
                title="T",
                intro="i",
                sections=[WrittenSection(heading="A", body="b")],
                conclusion="c",
            ),
        },
    )
    done = await env.repo.create_blog("finished", BlogOptions())
    await env.repo.update_blog(done.id, {"status": BlogStatus.DONE})

    fresh = make_env()  # "the next start"
    await fresh.runner.recover()

    research = await fresh.get(str(stuck_research))
    assert (research["status"], research["error"]) == ("failed", INTERRUPTED)
    revision = await fresh.get(str(stuck_revision.id))
    assert (revision["status"], revision["error"]) == ("awaiting_review", EDIT_INTERRUPTED)
    assert (await fresh.get(str(done.id)))["status"] == "done"  # untouched


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


async def images_blog(env: Env) -> str:
    blog_id = await env.create(images=True)
    blog = await env.settled(blog_id)
    assert blog["outline"]["sections"][1]["image_prompt"] == "dots clustering by meaning"
    assert (await env.approve(blog_id)).status_code == 202
    assert (await env.settled(blog_id))["status"] == "awaiting_review"
    return blog_id


async def test_images_are_made_where_the_writer_placed_them(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await images_blog(env)
    blog = await env.get(blog_id)

    assert len(blog["images"]) == 1
    image = blog["images"][0]
    assert image["section_index"] == 1
    assert image["alt_text"] == "dots pulled toward a query dot"
    assert image["url"].startswith(f"/media/blogs/{blog_id}/") and image["url"].endswith(".png")
    # In the article, right after the paragraph it illustrates:
    section = blog["content_md"].split("## How search works\n\n")[1].split("\n\n## ")[0]
    assert section == (
        "Search finds the nearest neighbours [[2]](https://b.example/ann).\n\n"
        f"![dots pulled toward a query dot]({image['url']})"
    )

    # The prompt: short, specific, and about THIS spot in THIS post.
    (prompt,) = env.images.prompts
    assert 'titled "Vector Databases, Simply"' in prompt
    assert 'section "How search works"' in prompt
    assert "Show: dots pulled toward a query dot" in prompt
    assert "Search finds the nearest neighbours" in prompt  # the paragraph before it
    assert "No text" in prompt
    assert len(prompt) < 900

    served = await env.client.get(image["url"])
    assert (served.status_code, served.content) == (200, TINY_PNG)


async def test_images_off_makes_no_pictures(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await env.create()  # images default to off
    blog = await env.settled(blog_id)
    assert all(s["image_prompt"] is None for s in blog["outline"]["sections"])
    await env.approve(blog_id)
    blog = await env.settled(blog_id)
    assert (blog["images"], env.images.prompts) == ([], [])
    assert "![" not in blog["content_md"] and "[[IMAGE" not in blog["content_md"]


async def test_a_failed_picture_never_fails_the_blog(make_env: EnvFactory) -> None:
    env = make_env(images=FakeImageClient(fail_when="query dot"))
    blog_id = await images_blog(env)
    blog = await env.get(blog_id)
    assert (blog["status"], blog["error"], blog["images"]) == ("awaiting_review", None, [])
    assert "![" not in blog["content_md"] and "[[IMAGE" not in blog["content_md"]


async def test_edits_and_rejects_keep_pictures_without_paying_again(make_env: EnvFactory) -> None:
    env = make_env()
    blog_id = await images_blog(env)
    url = (await env.get(blog_id))["images"][0]["url"]

    await env.review(blog_id, "edit", "make section 2 shorter")
    edited = await env.settled(blog_id)
    await env.review(blog_id, "reject", "too technical")
    rejected = await env.settled(blog_id)

    assert len(env.images.prompts) == 1  # made once
    for blog in (edited, rejected):
        assert blog["status"] == "awaiting_review"
        assert f"]({url})" in blog["content_md"]


async def test_images_without_a_configured_image_model_are_refused(make_env: EnvFactory) -> None:
    env = make_env(images_configured=False)
    response = await env.client.post(
        "/api/blogs", json={"topic": TOPIC, "options": {"images": True}}
    )
    assert response.status_code == 503
    assert "Turn images off" in response.json()["error"]["message"]
    assert (await env.client.post("/api/blogs", json={"topic": TOPIC})).status_code == 202


async def test_progress_shows_image_generation(make_env: EnvFactory) -> None:
    env = make_env(images=FakeImageClient(delay=0.5))
    blog_id = await env.create(images=True)
    await env.runner.wait_idle()
    await env.approve(blog_id)
    stages = set()
    for _ in range(200):
        stages.add((await env.get(blog_id))["stage"])
        if "generating_images:0/1" in stages:
            break
        await asyncio.sleep(0.01)
    assert "generating_images:0/1" in stages
    assert len((await env.settled(blog_id))["images"]) == 1

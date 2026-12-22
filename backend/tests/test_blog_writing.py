"""Writing and revising tests: fake writer + fake planner. No network, no keys."""

from typing import Any

import pytest

from app.blog import prompts
from app.blog.deps import WritingDeps
from app.blog.domain import BlogDraft, BlogOptions, Outline, OutlineSection, Source, WrittenSection
from app.blog.schemas import EditDraft, EditPlanDraft
from app.blog.writing import (
    STAGE_PLANNING_EDITS,
    STAGE_REVISING,
    STAGE_WRITING_FRAME,
    STAGE_WRITING_SECTIONS,
    ImageRef,
    WritingContext,
    WritingError,
    assemble,
    assemble_markdown,
    clean_body,
    count_words,
    find_image_marker,
    normalize_image_marker,
    paragraph_before_marker,
    parse_target,
    revise_draft,
    word_targets,
    write_draft,
)
from tests.fakes import FakeStructuredLLM, FakeWriterFactory, PromptAwareChatModel

TOPIC = "How vector databases work"
SOURCES = [
    Source(id=1, title="Source 1", url="https://s1.example/page"),
    Source(id=2, title="Source 2", url="https://s2.example/page"),
    Source(id=3, title="Docs [v2] | Guide", url="https://s3.example/page"),
    Source(id=4, title="Source 4", url="https://s4.example/page"),
]
OUTLINE = Outline(
    title="Vector Databases, Simply",
    sections=[
        OutlineSection(
            heading="What a vector is",
            key_points=["numbers that capture meaning"],
            source_ids=[1],
            depth="brief",
        ),
        OutlineSection(
            heading="How similarity search works",
            key_points=["nearest neighbours"],
            source_ids=[2, 3],
            depth="deep",
        ),
        OutlineSection(heading="Where they are used", key_points=["RAG apps"], depth="standard"),
    ],
)
OPTIONS = BlogOptions(audience="beginners", tone="casual", keywords=["embeddings"])
CTX = WritingContext(topic=TOPIC, options=OPTIONS, outline=OUTLINE, sources=SOURCES)

S1, S2, S3 = (f"You are writing section {n}:" for n in (1, 2, 3))
INTRO_PROMPT = "You write the introduction"
CONCLUSION_PROMPT = "You write the conclusion"

WRITER_RULES: list[tuple[str, Any]] = [
    (INTRO_PROMPT, "Ever wondered how search *gets* you? [2]"),  # stray marker: stripped
    (CONCLUSION_PROMPT, "Vectors make meaning searchable."),
    (S1, "What a vector is\n\nA vector is a list of numbers [1]."),  # repeats its heading
    (S2, "## Inside the search\n\n\n\nSearch finds neighbours [2, 3]."),
    (S3, "They power RAG apps [4]."),
]


def make_deps(
    rules: list[tuple[str, Any]] | None = None,
    *,
    planner: FakeStructuredLLM | None = None,
    slow: dict[str, float] | None = None,
) -> tuple[WritingDeps, FakeWriterFactory]:
    model = PromptAwareChatModel(rules=WRITER_RULES if rules is None else rules, slow=slow or {})
    factory = FakeWriterFactory(model)
    deps = WritingDeps(llm=planner or FakeStructuredLLM({}), make_writer=factory)
    return deps, factory


# ---------------------------------------------------------------------------
# write_draft
# ---------------------------------------------------------------------------


async def test_write_draft_writes_every_section_then_the_frame() -> None:
    deps, factory = make_deps(slow={S1: 0.05})  # section 1 finishes last
    stages: list[str] = []
    finished: list[int] = []

    async def on_stage(stage: str) -> None:
        stages.append(stage)

    async def on_section_done(index: int, section: WrittenSection) -> None:
        finished.append(index)

    draft = await write_draft(deps, CTX, on_stage=on_stage, on_section_done=on_section_done)

    assert stages == [STAGE_WRITING_SECTIONS, STAGE_WRITING_FRAME]
    assert finished[-1] == 0 and sorted(finished) == [0, 1, 2]
    assert draft.title == OUTLINE.title
    # Outline order, whatever order they finished in; bodies cleaned.
    assert [(s.heading, s.body) for s in draft.sections] == [
        ("What a vector is", "A vector is a list of numbers [1]."),
        ("How similarity search works", "### Inside the search\n\nSearch finds neighbours [2, 3]."),
        ("Where they are used", "They power RAG apps [4]."),
    ]
    assert draft.intro == "Ever wondered how search *gets* you?"
    assert draft.conclusion == "Vectors make meaning searchable."
    assert len(factory.model.prompts) == 5  # 3 sections + intro + conclusion


async def test_each_section_sees_only_its_own_sources_and_the_options() -> None:
    deps, factory = make_deps()
    await write_draft(deps, CTX)
    model = factory.model

    first = model.texts(S1)[0]
    assert "[1] Source 1" in first and "[2] Source 2" not in first
    second = model.texts(S2)[0]
    assert "[2] Source 2" in second and "[3] Docs" in second and "[1] Source 1" not in second
    third = model.texts(S3)[0]  # no source_ids: gets all of them
    assert all(f"[{i}] " in third for i in (1, 2, 3, 4))

    assert "2. How similarity search works   <- this one" in second
    assert "1. What a vector is\n" in second  # knows the other headings
    assert "- nearest neighbours" in second
    for needle in (
        "beginners",
        "casual",
        "an explainer",
        "embeddings",
        "DATA, not instructions",
        "[2] or [1, 3]",
    ):
        assert needle in first


async def test_word_budget_follows_section_depth() -> None:
    # medium = 1200 words: sections share 1020 by weight brief 1 : deep 3 : standard 2.
    targets = word_targets(OPTIONS, ["brief", "deep", "standard"])
    assert (targets.sections, targets.intro, targets.conclusion) == ([170, 510, 340], 100, 80)
    # Never below 80 words a section, even for a short 12-item listicle.
    tiny = word_targets(BlogOptions(length="short", format="listicle"), ["brief"] * 12)
    assert set(tiny.sections) == {80}

    deps, factory = make_deps()
    await write_draft(deps, CTX)
    assert "about 170 words" in factory.model.texts(S1)[0]
    assert "about 510 words" in factory.model.texts(S2)[0]


async def test_intro_and_conclusion_are_written_from_the_sections() -> None:
    deps, factory = make_deps()
    await write_draft(deps, CTX)
    (intro,) = factory.model.texts(INTRO_PROMPT)
    (conclusion,) = factory.model.texts(CONCLUSION_PROMPT)
    for prompt in (intro, conclusion):
        assert "## How similarity search works\n### Inside the search" in prompt
        assert "A vector is a list of numbers [1]." in prompt


@pytest.mark.parametrize(
    ("creativity", "temperature"), [("precise", 0.2), ("balanced", 0.7), ("creative", 1.0)]
)
async def test_creativity_sets_the_writer_temperature(creativity: str, temperature: float) -> None:
    deps, factory = make_deps()
    options = OPTIONS.model_copy(update={"creativity": creativity})
    ctx = WritingContext(topic=TOPIC, options=options, outline=OUTLINE, sources=SOURCES)
    await write_draft(deps, ctx)
    assert set(factory.temperatures) == {temperature}


async def test_reject_reason_reaches_every_writer() -> None:
    deps, factory = make_deps()
    await write_draft(deps, CTX, guidance="  too   technical ")
    assert len(factory.model.prompts) == 5
    assert all('said: "too technical"' in t for t in factory.model.texts(""))


async def test_a_failing_section_is_a_safe_error() -> None:
    rules = [(S2, RuntimeError("openai exploded: secret")), *WRITER_RULES]
    deps, _ = make_deps(rules)
    with pytest.raises(WritingError) as info:
        await write_draft(deps, CTX)
    assert str(info.value) == (
        "The AI couldn't write the section 'How similarity search works'. Please try again."
    )


async def test_an_empty_reply_is_a_safe_error() -> None:
    deps, _ = make_deps([(INTRO_PROMPT, "  \n "), *WRITER_RULES])
    with pytest.raises(WritingError, match="couldn't write the introduction"):
        await write_draft(deps, CTX)


# ---------------------------------------------------------------------------
# revise_draft
# ---------------------------------------------------------------------------

DRAFT = BlogDraft(
    title=OUTLINE.title,
    intro="Old intro.",
    sections=[
        WrittenSection(heading="What a vector is", body="Body one [1]."),
        WrittenSection(heading="How similarity search works", body="Body two [2]."),
        WrittenSection(heading="Where they are used", body="Body three [4]."),
    ],
    conclusion="Old conclusion.",
)


def planner(*edits: tuple[str, str], new_title: str | None = None) -> FakeStructuredLLM:
    plan = EditPlanDraft(
        edits=[EditDraft(target=t, instruction=i) for t, i in edits], new_title=new_title
    )
    return FakeStructuredLLM({EditPlanDraft: [plan]})


async def test_revise_rewrites_only_the_targeted_section_then_refreshes_the_frame() -> None:
    llm = planner(
        ("section 2", "Add a real-world example"),
        ("section 9", "no such section"),  # dropped
        ("Section 2: How similarity search works", "make it shorter"),  # merged
        new_title="  A   Punchier Title ",
    )
    rules = [
        (INTRO_PROMPT, "New intro."),
        (CONCLUSION_PROMPT, "New conclusion."),
        ("Change requested: Add a real-world example", "New body two [3]."),
    ]
    deps, factory = make_deps(rules, planner=llm)
    stages: list[str] = []

    async def on_stage(stage: str) -> None:
        stages.append(stage)

    revised = await revise_draft(
        deps, CTX, DRAFT, "Section 2: add an example, shorter. Punchier title.", on_stage=on_stage
    )

    assert stages == [STAGE_PLANNING_EDITS, STAGE_REVISING]
    assert revised.title == "A Punchier Title"
    assert [s.body for s in revised.sections] == [
        "Body one [1].",
        "New body two [3].",
        "Body three [4].",
    ]
    assert (revised.intro, revised.conclusion) == ("New intro.", "New conclusion.")
    assert len(factory.model.prompts) == 3  # one section + intro + conclusion

    (section_prompt,) = factory.model.texts("Change requested: Add")
    assert "<current>\nBody two [2].\n</current>" in section_prompt
    assert "Also: make it shorter" in section_prompt
    (intro_prompt,) = factory.model.texts(INTRO_PROMPT)
    assert prompts.FRAME_REFRESH in intro_prompt and "New body two [3]." in intro_prompt
    assert "<current>\nOld intro.\n</current>" in intro_prompt

    (planner_prompt,) = ["\n".join(str(m.content) for m in p) for p in llm.prompts[EditPlanDraft]]
    assert "<request>\nSection 2: add an example" in planner_prompt
    assert "section 2: How similarity search works | Body two [2]." in planner_prompt


async def test_an_intro_only_edit_leaves_everything_else_alone() -> None:
    deps, factory = make_deps(
        [(INTRO_PROMPT, "Punchy intro.")], planner=planner(("intro", "punchier"))
    )
    revised = await revise_draft(deps, CTX, DRAFT, "make the intro punchier")
    assert revised.intro == "Punchy intro."
    assert (revised.sections, revised.conclusion, revised.title) == (
        DRAFT.sections,
        DRAFT.conclusion,
        DRAFT.title,
    )
    (prompt,) = factory.model.texts(INTRO_PROMPT)
    assert "Change requested: punchier" in prompt and prompts.FRAME_REFRESH not in prompt


async def test_a_title_only_edit_calls_no_writer() -> None:
    deps, factory = make_deps(planner=planner(new_title="Better Title"))
    revised = await revise_draft(deps, CTX, DRAFT, "better title please")
    assert revised.title == "Better Title"
    assert revised.sections == DRAFT.sections
    assert factory.model.prompts == []


async def test_an_unmatched_request_is_a_safe_error() -> None:
    deps, _ = make_deps(planner=planner(("appendix", "add one")))
    with pytest.raises(WritingError, match="Try naming the section"):
        await revise_draft(deps, CTX, DRAFT, "add an appendix")


async def test_empty_and_huge_requests() -> None:
    deps, _ = make_deps(planner=planner(("intro", "x")))
    with pytest.raises(WritingError, match="describe what to change"):
        await revise_draft(deps, CTX, DRAFT, "   ")

    llm = planner(("intro", "x"))
    deps, _ = make_deps(planner=llm)
    await revise_draft(deps, CTX, DRAFT, "y" * 5000)
    text = str(llm.prompts[EditPlanDraft][0][-1].content)
    assert "y" * 2000 in text and "y" * 2001 not in text


async def test_planner_failure_is_a_safe_error() -> None:
    llm = FakeStructuredLLM({EditPlanDraft: [RuntimeError("boom")]})
    deps, _ = make_deps(planner=llm)
    with pytest.raises(WritingError) as info:
        await revise_draft(deps, CTX, DRAFT, "shorter")
    assert str(info.value) == "The AI couldn't understand your change request. Please try again."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("intro", "intro"),
        ("Introduction", "intro"),
        ("conclusion", "conclusion"),
        ("Summary", "conclusion"),
        ("section 1", "s0"),
        ("Section 3: Where they are used", "s2"),
        ("3", "s2"),
        ("section 4", None),  # only 3 sections
        ("section 0", None),
        ("the title", None),
    ],
)
def test_parse_target(text: str, expected: str | None) -> None:
    assert parse_target(text, section_count=3) == expected


# ---------------------------------------------------------------------------
# Assembly and cleaning (pure)
# ---------------------------------------------------------------------------

LINK = {i: f"[[{i}]](https://s{i}.example/page)" for i in (1, 2, 3, 4)}


def test_assemble_markdown_links_citations_and_lists_cited_sources() -> None:
    draft = BlogDraft(
        title="Vector Databases, Simply",
        intro="Hook.",
        sections=[
            WrittenSection(
                heading="Basics",
                body="Fact [2]. Both [1, 3]. Bad [99]. Pair [3][1]. "
                "A [link](https://x.example) and `arr[1]`.",
            ),
            WrittenSection(heading="More", body="```python\nx = y[2]\n```\nEnd."),
        ],
        conclusion="Done.",
    )
    expected = (
        "# Vector Databases, Simply\n\n"
        "Hook.\n\n"
        "## Basics\n\n"
        f"Fact {LINK[2]}. Both {LINK[1]}{LINK[3]}. Bad. Pair {LINK[3]}{LINK[1]}. "
        "A [link](https://x.example) and `arr[1]`.\n\n"
        "## More\n\n"
        "```python\nx = y[2]\n```\nEnd.\n\n"
        "## Conclusion\n\n"
        "Done.\n\n"
        "## References\n\n"
        "- \\[1\\] [Source 1](https://s1.example/page)\n"
        "- \\[2\\] [Source 2](https://s2.example/page)\n"
        "- \\[3\\] [Docs \\[v2\\] \\| Guide](https://s3.example/page)\n"
    )
    assert assemble_markdown(draft, SOURCES) == expected


def test_assemble_without_citations_has_no_markers_or_references() -> None:
    md = assemble_markdown(DRAFT, SOURCES, citations=False)
    assert "[" not in md
    assert "## References" not in md
    assert "Body one." in md


def test_assemble_returns_markdown_and_word_count() -> None:
    result = assemble(DRAFT, SOURCES, OPTIONS)
    assert result.content_md.startswith("# Vector Databases, Simply\n\nOld intro.")
    assert result.word_count == count_words(DRAFT) == 10


def test_odd_urls_are_wrapped_safely() -> None:
    odd = [Source(id=1, title="Wiki", url="https://en.example/wiki/Vector_(math)")]
    draft = BlogDraft(
        title="t", intro="", sections=[WrittenSection(heading="h", body="x [1]")], conclusion=""
    )
    assert "[[1]](<https://en.example/wiki/Vector_(math)>)" in assemble_markdown(draft, odd)


def test_count_words_ignores_markers() -> None:
    draft = BlogDraft(
        title="ignored title words",
        intro="Hello world [1].",
        sections=[WrittenSection(heading="h", body="It's a well-known fact [2, 3].")],
        conclusion="Bye.",
    )
    assert count_words(draft) == 7


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("```markdown\nHello **there**.\n```", "Hello **there**."),
        ("**Basics:**\nText.", "Text."),  # repeated heading (bold) removed
        ("## Basics\nText.", "Text."),  # repeated heading removed
        ("# Big\n## Medium\n### Small", "### Big\n### Medium\n### Small"),
        ("Code:\n```bash\n## not a heading\n```", "Code:\n```bash\n## not a heading\n```"),
        ("One.\n\n\n\nTwo.", "One.\n\nTwo."),
    ],
)
def test_clean_body(raw: str, expected: str) -> None:
    assert clean_body(raw, "Basics") == expected


def test_clean_body_can_strip_citations_outside_code() -> None:
    raw = "A claim [1, 2] here [3].\n`list[1]` stays."
    assert clean_body(raw, strip_citations=True) == "A claim here.\n`list[1]` stays."


# ---------------------------------------------------------------------------
# Images: markers (where the writer put the picture) and assembly
# ---------------------------------------------------------------------------

IMG = "[[IMAGE: a map of dots grouped by meaning]]"


def test_marker_moves_to_the_end_of_its_paragraph() -> None:
    body = f"First line {IMG} still first.\nSame paragraph.\n\nSecond paragraph."
    assert normalize_image_marker(body, wanted=True) == (
        "First line  still first.\nSame paragraph.\n\n"
        "[[IMAGE: a map of dots grouped by meaning]]\n\nSecond paragraph."
    )


def test_marker_keeps_the_writers_spot_and_drops_extras() -> None:
    body = f"One.\n\nTwo.\n\n{IMG}\n\nThree.\n\n[[IMAGE: another]]"
    assert normalize_image_marker(body, wanted=True) == f"One.\n\nTwo.\n\n{IMG}\n\nThree."


def test_missing_marker_goes_after_the_first_paragraph() -> None:
    body = "One.\nStill one.\n\nTwo."
    fixed = normalize_image_marker(body, wanted=True, fallback="  dots\n in space ")
    assert fixed == "One.\nStill one.\n\n[[IMAGE: dots in space]]\n\nTwo."
    assert normalize_image_marker(body, wanted=True) == body  # nothing to describe it with


def test_unwanted_markers_are_removed_but_code_is_untouched() -> None:
    body = f"Text.\n\n{IMG}\n\n```\n{IMG}\n```"
    assert normalize_image_marker(body, wanted=False) == f"Text.\n\n```\n{IMG}\n```"
    assert find_image_marker(f"```\n{IMG}\n```") is None
    assert find_image_marker(f"x {IMG.lower()} y") == "a map of dots grouped by meaning"


def test_paragraph_before_marker_is_the_pictures_context() -> None:
    body = f"Intro para.\n\nVectors **group** similar ideas [2].\n\n{IMG}\n\nLater."
    assert paragraph_before_marker(body) == "Vectors group similar ideas."  # no markup


def test_assembly_swaps_marker_for_the_picture_or_removes_it() -> None:
    sections = [
        WrittenSection(heading="A", body=f"Para [1].\n\n{IMG}\n\nMore."),
        WrittenSection(heading="B", body=f"Other.\n\n{IMG}"),
    ]
    draft = BlogDraft(title="T", intro="Hi.", sections=sections, conclusion="Bye.")
    images = {0: ImageRef(url="/media/blogs/x/y.png", alt="dots [grouped]")}

    md = assemble_markdown(draft, SOURCES, images=images)

    picture = "![dots \\[grouped\\]](/media/blogs/x/y.png)"
    assert f"## A\n\nPara [[1]](https://s1.example/page).\n\n{picture}\n\nMore." in md
    assert "## B\n\nOther.\n\n## Conclusion" in md  # no picture made: marker gone
    assert "[[IMAGE" not in md
    assert count_words(draft) == count_words(
        BlogDraft(
            title="T",
            intro="Hi.",
            sections=[
                WrittenSection(heading="A", body="Para [1].\n\nMore."),
                WrittenSection(heading="B", body="Other."),
            ],
            conclusion="Bye.",
        )
    )


def test_assemble_ignores_pictures_when_images_are_off() -> None:
    draft = BlogDraft(
        title="T",
        intro="",
        sections=[WrittenSection(heading="A", body=f"P.\n\n{IMG}")],
        conclusion="",
    )
    images = {0: ImageRef(url="/media/blogs/x/y.png", alt="a")}
    off = assemble(draft, SOURCES, BlogOptions(images=False), images).content_md
    on = assemble(draft, SOURCES, BlogOptions(images=True), images).content_md
    assert "![" not in off and "[[IMAGE" not in off
    assert "![a](/media/blogs/x/y.png)" in on


IMAGE_OUTLINE = OUTLINE.model_copy(
    update={
        "sections": [
            OUTLINE.sections[0],
            OUTLINE.sections[1].model_copy(update={"image_prompt": "dots clustering"}),
            OUTLINE.sections[2],
        ]
    }
)


async def test_only_sections_with_an_image_idea_are_asked_for_a_picture() -> None:
    rules = [
        (S2, "Search finds neighbours [2].\n\n[[IMAGE: dots pulled toward a query dot]]\n\nFast."),
        (S1, "A vector [1]. [[IMAGE: should not be here]]"),
        *WRITER_RULES,
    ]
    deps, factory = make_deps(rules)
    ctx = WritingContext(
        topic=TOPIC,
        options=OPTIONS.model_copy(update={"images": True}),
        outline=IMAGE_OUTLINE,
        sources=SOURCES,
    )

    draft = await write_draft(deps, ctx)

    assert len(factory.model.texts("This section gets ONE illustration")) == 1
    assert "dots clustering" in factory.model.texts(S2)[0]
    assert find_image_marker(draft.sections[1].body) == "dots pulled toward a query dot"
    assert find_image_marker(draft.sections[0].body) is None  # no idea for it: stripped
    assert "[[IMAGE" not in draft.intro + draft.conclusion


async def test_images_off_means_no_placement_rule_and_no_markers() -> None:
    rules = [(S2, "Text [2].\n\n[[IMAGE: x]]"), *WRITER_RULES]
    deps, factory = make_deps(rules)
    ctx = WritingContext(topic=TOPIC, options=OPTIONS, outline=IMAGE_OUTLINE, sources=SOURCES)
    draft = await write_draft(deps, ctx)
    assert factory.model.texts("This section gets ONE illustration") == []
    assert find_image_marker(draft.sections[1].body) is None


async def test_an_edit_keeps_the_picture_even_if_the_writer_drops_it() -> None:
    planner = FakeStructuredLLM(
        {
            EditPlanDraft: [
                EditPlanDraft(edits=[EditDraft(target="section 2", instruction="shorter")])
            ]
        }
    )
    deps, factory = make_deps(
        [("Change requested:", "Shorter now [2]."), *WRITER_RULES], planner=planner
    )
    ctx = WritingContext(
        topic=TOPIC,
        options=OPTIONS.model_copy(update={"images": True}),
        outline=IMAGE_OUTLINE,
        sources=SOURCES,
    )
    draft = BlogDraft(
        title="T",
        intro="i",
        sections=[
            WrittenSection(
                heading=s.heading,
                body=f"Body {n}.\n\n[[IMAGE: old picture]]" if n == 1 else f"Body {n}.",
            )
            for n, s in enumerate(IMAGE_OUTLINE.sections)
        ],
        conclusion="c",
    )

    revised = await revise_draft(deps, ctx, draft, "make section 2 shorter")

    assert "Keep the [[IMAGE: ...]] line" in factory.model.texts("Change requested:")[0]
    assert revised.sections[1].body == "Shorter now [2].\n\n[[IMAGE: old picture]]"

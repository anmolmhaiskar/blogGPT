import uuid
from pathlib import Path

import pytest

from app.storage.media import (
    MAX_FILE_BYTES,
    InvalidMediaKeyError,
    LocalMediaStorage,
    blog_image_key,
    blog_prefix,
)

BLOG = uuid.uuid4()


async def test_save_writes_the_file(tmp_path: Path) -> None:
    media = LocalMediaStorage(tmp_path)
    key = blog_image_key(BLOG, uuid.uuid4())

    await media.save(key, b"png-bytes")
    await media.save(key, b"new-bytes")  # replacing is fine

    assert (tmp_path / key).read_bytes() == b"new-bytes"
    assert not list((tmp_path / blog_prefix(BLOG)).glob(".*.tmp"))  # no temp files left


def test_url_for(tmp_path: Path) -> None:
    key = blog_image_key(BLOG, uuid.uuid4(), "webp")
    assert LocalMediaStorage(tmp_path, base_url="/media/").url_for(key) == f"/media/{key}"


async def test_delete_prefix_removes_only_that_blog(tmp_path: Path) -> None:
    media = LocalMediaStorage(tmp_path)
    other = uuid.uuid4()
    await media.save(blog_image_key(BLOG, uuid.uuid4()), b"a")
    await media.save(blog_image_key(other, uuid.uuid4()), b"b")

    await media.delete_prefix(blog_prefix(BLOG))
    await media.delete_prefix(blog_prefix(BLOG))  # deleting twice is harmless

    assert not (tmp_path / blog_prefix(BLOG)).exists()
    assert (tmp_path / blog_prefix(other)).exists()


@pytest.mark.parametrize(
    "key",
    [
        "../secret.png",
        f"blogs/{BLOG}/../../../etc/passwd",
        "/etc/passwd",
        f"blogs/{BLOG}/{uuid.uuid4()}.exe",
        f"blogs/{BLOG}/not-a-uuid.png",
        f"other/{BLOG}/{uuid.uuid4()}.png",
    ],
)
async def test_bad_keys_are_refused(tmp_path: Path, key: str) -> None:
    media = LocalMediaStorage(tmp_path)
    with pytest.raises(InvalidMediaKeyError):
        await media.save(key, b"x")
    with pytest.raises(InvalidMediaKeyError):
        media.url_for(key)


async def test_bad_prefixes_are_refused(tmp_path: Path) -> None:
    media = LocalMediaStorage(tmp_path)
    for prefix in ["", "blogs/", "../", f"blogs/{BLOG}"]:
        with pytest.raises(InvalidMediaKeyError):
            await media.delete_prefix(prefix)


async def test_huge_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="too large"):
        await LocalMediaStorage(tmp_path).save(
            blog_image_key(BLOG, uuid.uuid4()), b"x" * (MAX_FILE_BYTES + 1)
        )

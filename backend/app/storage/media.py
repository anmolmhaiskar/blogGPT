"""Where image *files* live. The `blog_images` table only stores each file's key.

`MediaStorage` is the interface (a Protocol, like a TS interface). Today the files go to a
local folder (`LocalMediaStorage`); in production you'd write `S3MediaStorage` with the same
three methods and change one line in main.py. Nothing else changes.

Keys look like "blogs/<blog_id>/<image_id>.png". JS parallel: an S3 object key.
"""

import asyncio
import re
import shutil
import uuid
from pathlib import Path
from typing import Literal, Protocol

MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB: far above any generated image

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# Only these exact shapes are allowed, so a key can never point outside our folder.
_KEY_RE = re.compile(rf"blogs/{_UUID}/{_UUID}\.(png|jpg|webp)")
_PREFIX_RE = re.compile(rf"blogs/{_UUID}/")

ImageFormat = Literal["png", "jpg", "webp"]


class InvalidMediaKeyError(ValueError):
    """The key isn't one we create (e.g. "../../etc/passwd")."""


def blog_image_key(blog_id: uuid.UUID, image_id: uuid.UUID, fmt: ImageFormat = "png") -> str:
    """Build a valid key for a blog image. Use this instead of formatting keys by hand."""
    return f"blogs/{blog_id}/{image_id}.{fmt}"


def blog_prefix(blog_id: uuid.UUID) -> str:
    """The "folder" holding all of a blog's images, for delete_prefix()."""
    return f"blogs/{blog_id}/"


class MediaStorage(Protocol):
    async def save(self, key: str, data: bytes) -> None:
        """Store the bytes under this key, replacing any existing file."""
        ...

    async def delete_prefix(self, prefix: str) -> None:
        """Delete every file under this prefix, e.g. all of one blog's images."""
        ...

    def url_for(self, key: str) -> str:
        """The URL the browser uses for this file, e.g. "/media/blogs/<id>/<id>.png"."""
        ...


class LocalMediaStorage:
    """Files in a folder on this machine. Served over HTTP at `base_url` (wired in Step 6)."""

    def __init__(self, root: Path, base_url: str = "/media") -> None:
        self._root = root.resolve()
        self._base_url = base_url.rstrip("/")

    def _path(self, key: str, pattern: re.Pattern[str]) -> Path:
        if not pattern.fullmatch(key):
            raise InvalidMediaKeyError(f"invalid media key: {key!r}")
        path = (self._root / key).resolve()
        # Belt and braces: even a valid-looking key must stay inside the root folder.
        if not path.is_relative_to(self._root):
            raise InvalidMediaKeyError(f"invalid media key: {key!r}")
        return path

    async def save(self, key: str, data: bytes) -> None:
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"file too large: {len(data)} bytes")
        path = self._path(key, _KEY_RE)
        # Disk I/O blocks; run it in a worker thread so the event loop keeps serving other
        # requests. JS parallel: why Node has fs.promises.
        await asyncio.to_thread(_write_atomic, path, data)

    async def delete_prefix(self, prefix: str) -> None:
        path = self._path(prefix, _PREFIX_RE)
        await asyncio.to_thread(shutil.rmtree, path, ignore_errors=True)

    def url_for(self, key: str) -> str:
        self._path(key, _KEY_RE)  # validate only
        return f"{self._base_url}/{key}"


def _write_atomic(path: Path, data: bytes) -> None:
    """Write to a temp file, then rename: a reader never sees a half-written image."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)

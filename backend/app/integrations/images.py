"""Image generation (OpenAI image models), used by the blog writer.

`ImageClient` is the interface (a Protocol, like a TS interface): `generate(prompt) -> bytes`.
Tests pass a fake that returns a tiny PNG. To switch providers, write a class with the same
method and return it from `create_image_client()`.
"""

import base64
from typing import Literal, Protocol

import httpx

from app.core.config import ImageQuality, ImageSize, Settings

IMAGE_TIMEOUT_SECONDS = 180.0  # image models are slow; a minute or more is normal
ImageFormat = Literal["png", "webp", "jpg"]


class ImageGenerationError(Exception):
    """The image model returned nothing usable."""


class ImageClient(Protocol):
    format: ImageFormat  # the file type `generate` returns

    async def generate(self, prompt: str) -> bytes: ...


class OpenAIImageClient:
    format: ImageFormat = "webp"  # much smaller than PNG, fine for illustrations

    def __init__(self, api_key: str, *, model: str, quality: ImageQuality, size: ImageSize) -> None:
        # Imported here so importing this module never loads the OpenAI client.
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, timeout=IMAGE_TIMEOUT_SECONDS, max_retries=1)
        self._model = model
        self._quality = quality
        self._size = size

    async def generate(self, prompt: str) -> bytes:
        response = await self._client.images.generate(
            model=self._model,
            prompt=prompt,
            n=1,
            size=self._size,
            quality=self._quality,
            output_format="webp",
        )
        item = response.data[0] if response.data else None
        if item is not None and item.b64_json:
            return base64.b64decode(item.b64_json)
        if item is not None and item.url:  # some models answer with a short-lived URL
            async with httpx.AsyncClient(timeout=60) as http:
                download = await http.get(item.url)
                download.raise_for_status()
                return download.content
        raise ImageGenerationError("the image model returned no image")


def create_image_client(settings: Settings) -> ImageClient | None:
    """The real image client, or None when OPENAI_API_KEY isn't set."""
    api_key = settings.openai_api_key.get_secret_value()
    if not api_key:
        return None
    return OpenAIImageClient(
        api_key,
        model=settings.blog_image_model,
        quality=settings.blog_image_quality,
        size=settings.blog_image_size,
    )

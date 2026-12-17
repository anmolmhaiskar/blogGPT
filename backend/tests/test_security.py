from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError

from app.core.config import DEV_DATABASE_URL, Settings
from app.core.security import MaxBodySizeMiddleware
from app.main import app

FAKE_DB_URL = "postgresql+asyncpg://app:strong@db/convogpt"  # pragma: allowlist secret
PROD_OK = {
    "app_env": "production",
    "openai_api_key": SecretStr("sk-test-not-real"),  # pragma: allowlist secret
    "database_url": SecretStr(FAKE_DB_URL),
    "cors_origins": ["https://chat.example.com"],
}


def client_for(application: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://test")


# ---------- startup validation ----------


def test_production_with_safe_settings_starts() -> None:
    Settings(_env_file=None, **PROD_OK)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"openai_api_key": SecretStr("")}, "OPENAI_API_KEY is empty"),
        ({"database_url": SecretStr(DEV_DATABASE_URL)}, "default dev credentials"),
        ({"cors_origins": ["*"]}, "insecure origins"),
        ({"cors_origins": ["http://localhost:5173"]}, "insecure origins"),
    ],
)
def test_production_refuses_insecure_defaults(override: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **{**PROD_OK, **override})  # type: ignore[arg-type]


def test_database_url_is_hidden_in_repr() -> None:
    settings = Settings(_env_file=None, **PROD_OK)  # type: ignore[call-arg]
    assert "strong" not in repr(settings)


# ---------- headers & CORS ----------


async def test_security_headers_present() -> None:
    async with client_for(app) as client:
        resp = await client.get("/health")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]


async def test_cors_preflight_rejects_unknown_origin() -> None:
    headers = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    async with client_for(app) as client:
        resp = await client.options("/health", headers=headers)
    assert resp.status_code == 400
    assert "access-control-allow-origin" not in resp.headers


async def test_cors_preflight_allows_configured_origin() -> None:
    headers = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"}
    async with client_for(app) as client:
        resp = await client.options("/health", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"


# ---------- body size limit ----------


def _echo_app(limit: int) -> FastAPI:
    test_app = FastAPI()

    @test_app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    test_app.add_middleware(MaxBodySizeMiddleware, max_bytes=limit)
    return test_app


async def test_small_body_allowed() -> None:
    async with client_for(_echo_app(100)) as client:
        resp = await client.post("/echo", content=b"x" * 50)
    assert resp.status_code == 200
    assert resp.json() == {"size": 50}


async def test_oversized_body_rejected_by_content_length() -> None:
    async with client_for(_echo_app(100)) as client:
        resp = await client.post("/echo", content=b"x" * 101)
    assert resp.status_code == 413


async def test_oversized_chunked_body_rejected() -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"x" * 40

    async with client_for(_echo_app(100)) as client:
        resp = await client.post("/echo", content=chunks())
    assert resp.status_code == 413

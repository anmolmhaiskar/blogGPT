"""Application settings, loaded from environment variables / the repo-root .env file."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Tests / CI set CONVOGPT_DISABLE_DOTENV=1 so they never load real secrets from disk.
ROOT_ENV_FILE: Path | None = (
    None
    if os.environ.get("CONVOGPT_DISABLE_DOTENV") == "1"
    else Path(__file__).resolve().parents[3] / ".env"
)

ImageQuality = Literal["low", "medium", "high", "auto"]
ImageSize = Literal["1536x1024", "1024x1024", "1024x1536"]

BACKEND_DIR = Path(__file__).resolve().parents[2]

DEV_DB_CREDENTIALS = "convogpt:convogpt@"  # pragma: allowlist secret
DEV_DATABASE_URL = f"postgresql+asyncpg://{DEV_DB_CREDENTIALS}localhost:5432/convogpt"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore")

    # App
    app_env: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"
    cors_origins: Annotated[list[str], NoDecode] = Field(default=["http://localhost:5173"])

    # OpenAI
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: float = 60.0

    # Tavily web search (optional: without a key the web_search tool is simply left out)
    tavily_api_key: SecretStr = SecretStr("")
    tavily_max_results: int = Field(default=5, ge=1, le=10)

    # LangSmith tracing (optional, off by default). When on, every prompt, tool call and reply
    # is sent to LangSmith's servers, so leave it off for anything sensitive.
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr = SecretStr("")
    langsmith_project: str = "convogpt"
    langsmith_endpoint: str = (
        ""  # only for non-default regions, e.g. https://eu.api.smith.langchain.com
    )

    # Blog writer (docs/BLOG_AGENT_DESIGN.md)
    blog_model: str = "gpt-4o-mini"  # research + outline (and, from Step 3, writing)
    blog_max_sources: int = Field(default=12, ge=1, le=30)
    blog_results_per_query: int = Field(default=5, ge=1, le=10)
    # Background jobs (research / writing) allowed at once: a cost guard against runaway clients.
    blog_max_running_jobs: int = Field(default=3, ge=1, le=20)
    # Images (only when a blog is created with images on). gpt-image-1 was shut down in
    # Oct 2026; the SDK suggests gpt-image-2.5-flare / -sunburst. Check OpenAI's pricing.
    blog_image_model: str = "gpt-image-2.5-flare"
    blog_image_quality: ImageQuality = "medium"
    blog_image_size: ImageSize = "1536x1024"

    # Agent / request guardrails
    max_input_chars: int = 8000
    agent_max_steps: int = 10
    # Only the most recent messages are sent to the LLM (cost + context-window guard).
    max_history_messages: int = 50
    max_request_bytes: int = 64 * 1024

    # Database (SecretStr so the password never shows up in repr/logs)
    # Local-dev default only; real deployments set DATABASE_URL.
    database_url: SecretStr = SecretStr(DEV_DATABASE_URL)

    # Where generated images are saved (LocalMediaStorage). Ignored by git.
    media_dir: Path = BACKEND_DIR / "media"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @model_validator(mode="after")
    def _refuse_insecure_non_dev(self) -> "Settings":
        """Fail fast instead of running staging/production with dev defaults."""
        if self.app_env == "development":
            return self
        problems: list[str] = []
        if not self.openai_api_key.get_secret_value():
            problems.append("OPENAI_API_KEY is empty")
        if DEV_DB_CREDENTIALS in self.database_url.get_secret_value():
            problems.append("DATABASE_URL uses the default dev credentials")
        bad_origins = [o for o in self.cors_origins if o == "*" or "localhost" in o]
        if bad_origins:
            problems.append(f"CORS_ORIGINS contains insecure origins: {bad_origins}")
        if problems:
            raise ValueError(f"Refusing to start in {self.app_env}: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

import os

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.observability import configure_langsmith

LANGSMITH_VARS = (
    "LANGSMITH_TRACING",
    "LANGSMITH_API_KEY",
    "LANGSMITH_PROJECT",
    "LANGSMITH_ENDPOINT",
)


@pytest.fixture(autouse=True)
def _restore_langsmith_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Setting each var first makes monkeypatch restore the original state after the test.
    for name in LANGSMITH_VARS:
        monkeypatch.setenv(name, "placeholder")


def test_disabled_by_default_forces_tracing_off() -> None:
    assert configure_langsmith(Settings(_env_file=None)) is False  # type: ignore[call-arg]
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_enabled_exports_settings_to_environment() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        langsmith_tracing=True,
        langsmith_api_key=SecretStr("ls-test-not-real"),  # pragma: allowlist secret
        langsmith_project="my-project",
    )
    assert configure_langsmith(settings) is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_PROJECT"] == "my-project"
    assert os.environ["LANGSMITH_API_KEY"] == "ls-test-not-real"  # pragma: allowlist secret


def test_tracing_without_key_stays_off() -> None:
    settings = Settings(_env_file=None, langsmith_tracing=True)  # type: ignore[call-arg]
    assert configure_langsmith(settings) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"

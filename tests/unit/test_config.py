"""Configuration defaults, environment overrides and startup failures."""

import os

import pytest
from pydantic import ValidationError

from reviewx.config import Settings
from reviewx.domain.models import Severity
from reviewx.main import create_app


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate settings from the developer's environment."""
    for key in list(os.environ):
        if key.upper().startswith("REVIEW_"):
            monkeypatch.delenv(key)


def test_defaults() -> None:
    """Match the limits and risk weights in the design."""
    settings = Settings()
    assert settings.max_diff_bytes == 500_000
    assert settings.max_chunk_bytes == 32_000
    assert settings.max_concurrency == 4
    assert settings.max_attempts == 3
    assert settings.max_provider_retries == 2
    assert settings.llm_timeout_seconds == 60
    assert settings.request_deadline_seconds == 300
    assert settings.log_level == "INFO"
    assert [settings.risk_weights[s] for s in Severity] == [0.05, 0.15, 0.35, 0.6]


def test_override_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read environment changes only when constructing a new application."""
    original = Settings()
    monkeypatch.setenv("REVIEW_MAX_CHUNK_BYTES", "64000")
    monkeypatch.setenv("REVIEW_MAX_CONCURRENCY", "2")
    monkeypatch.setenv("REVIEW_MAX_PROVIDER_RETRIES", "0")
    monkeypatch.setenv("REVIEW_LLM_TIMEOUT_SECONDS", "0.5")
    monkeypatch.setenv("REVIEW_RISK_WEIGHTS__HIGH", "0.4")
    settings: Settings = create_app().state.settings
    assert settings.max_chunk_bytes == 64_000
    assert settings.max_concurrency == 2
    assert settings.max_provider_retries == 0
    assert settings.llm_timeout_seconds == 0.5
    assert settings.risk_weights.high == 0.4
    assert settings.risk_weights.low == 0.05
    assert create_app(original).state.settings is original
    assert original.max_concurrency == 4


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_DIFF_BYTES", "-1"),
        ("MAX_CHUNK_BYTES", "0"),
        ("MAX_CONCURRENCY", "0"),
        ("MAX_ATTEMPTS", "0"),
        ("MAX_PROVIDER_RETRIES", "-1"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("REQUEST_DEADLINE_SECONDS", "0"),
        ("LOG_LEVEL", "verbose"),
        ("RISK_WEIGHTS__LOW", "-0.1"),
        ("RISK_WEIGHTS__HIGH", "1"),
        ("RISK_WEIGHTS__UNKNOWN", "0.4"),
    ],
)
def test_invalid_environment(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    """Fail before serving requests with invalid settings."""
    monkeypatch.setenv(f"REVIEW_{name}", value)
    with pytest.raises(ValidationError):
        create_app()

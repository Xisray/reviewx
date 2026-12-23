"""Service configuration loaded once per application instance."""

from typing import Literal

from pydantic import NonNegativeInt, PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from reviewx.domain.risk import RiskWeights


class Settings(BaseSettings):
    """Validated limits, timeouts and logging options for ReviewX."""

    model_config = SettingsConfigDict(
        env_prefix="REVIEW_", env_nested_delimiter="__", frozen=True, allow_inf_nan=False
    )

    max_diff_bytes: PositiveInt = 500_000
    max_chunk_bytes: PositiveInt = 32_000
    max_concurrency: PositiveInt = 4
    max_attempts: PositiveInt = 3
    max_provider_retries: NonNegativeInt = 2
    llm_timeout_seconds: PositiveFloat = 60
    request_deadline_seconds: PositiveFloat = 300
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    risk_weights: RiskWeights = RiskWeights()
    cors_origins: tuple[str, ...] = ("http://localhost:5500", "http://127.0.0.1:5500")

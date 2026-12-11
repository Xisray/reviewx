"""Service configuration loaded once per application instance."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from reviewx.domain.models import Severity

type Weight = Annotated[float, Field(ge=0, lt=1)]


class RiskWeights(BaseModel):
    """Risk contribution per severity at full confidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    low: Weight = 0.05
    medium: Weight = 0.15
    high: Weight = 0.35
    critical: Weight = 0.6

    def __getitem__(self, severity: Severity) -> float:
        """Return the configured weight for a finding."""
        return {
            Severity.LOW: self.low,
            Severity.MEDIUM: self.medium,
            Severity.HIGH: self.high,
            Severity.CRITICAL: self.critical,
        }[severity]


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

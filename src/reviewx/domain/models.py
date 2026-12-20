"""Validated review inputs, model output and service results."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator


class ProviderName(StrEnum):
    """Supported LLM providers."""

    OPENAI = "openai"
    GEMINI = "gemini"
    ANTHROPIC = "anthropic"


class Language(StrEnum):
    """Languages supported by the diff parser."""

    PYTHON = "python"


class Severity(StrEnum):
    """Impact of a reported issue."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Category(StrEnum):
    """Kind of issue identified by the reviewer."""

    BUG = "bug"
    SECURITY = "security"
    PERFORMANCE = "performance"
    MAINTAINABILITY = "maintainability"
    STYLE = "style"


type ModelName = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"\S")]
type Score = Annotated[float, Field(strict=True, ge=0, le=1)]


class _ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


class ReviewCommand(_ReviewModel):
    """Request-scoped review input, including a non-serializable credential."""

    diff: str = Field(min_length=1, repr=False)
    provider: ProviderName
    model: ModelName
    api_key: SecretStr = Field(min_length=1, exclude=True, repr=False)
    language: Language = Language.PYTHON

    @model_validator(mode="after")
    def _protect_reflected_fields(self) -> Self:
        key = self.api_key.get_secret_value()
        if key in self.diff or key in self.model:
            raise ValueError("Credentials cannot appear in public fields")
        return self


class ReviewComment(_ReviewModel):
    """One finding at a line in the new version of a file."""

    file: str = Field(pattern=r"\S")
    line: int = Field(strict=True, ge=1)
    severity: Severity
    category: Category
    message: str = Field(pattern=r"\S")
    suggestion: str | None = None
    confidence: Score


class LLMResponse(_ReviewModel):
    """Expected structured response for one diff chunk."""

    comments: tuple[ReviewComment, ...]


class ReviewMeta(_ReviewModel):
    """Aggregate counters for a completed review."""

    provider: ProviderName
    model: ModelName
    chunks: int = Field(strict=True, ge=1)
    attempts: int = Field(strict=True, ge=1)
    dropped_comments: int = Field(strict=True, ge=0)

    @model_validator(mode="after")
    def _check_attempts(self) -> Self:
        if self.attempts < self.chunks:
            raise ValueError("Each chunk requires at least one attempt")
        return self


class ReviewResult(_ReviewModel):
    """Validated findings, annotated input and aggregate risk."""

    comments: tuple[ReviewComment, ...]
    annotated_diff: str = Field(repr=False)
    risk_score: Score
    meta: ReviewMeta

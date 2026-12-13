"""Deterministic risk scoring for validated findings."""

import math
from collections.abc import Iterable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from reviewx.domain.models import ReviewComment, Severity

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


def calculate_risk(comments: Iterable[ReviewComment], weights: RiskWeights) -> float:
    """Combine severity and confidence across all accepted comments.

    Sum logarithms to retain precision for tiny contributions and keep the
    result strictly below one even when floating-point arithmetic saturates.
    """
    total = math.fsum(math.log1p(-weights[c.severity] * c.confidence) for c in comments)
    return min(abs(math.expm1(total)), math.nextafter(1.0, 0.0))

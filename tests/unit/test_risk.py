"""Risk aggregation across validated comments."""

import pytest

from reviewx.domain.models import Category, ReviewComment, Severity
from reviewx.domain.risk import RiskWeights, calculate_risk

FINDING = ReviewComment(
    file="x.py",
    line=1,
    severity=Severity.HIGH,
    category=Category.SECURITY,
    message="Unsafe query",
    confidence=0.9,
)


def test_combined_risk() -> None:
    """Apply the product formula once across all findings."""
    weights = RiskWeights()
    low = FINDING.model_copy(update={"severity": Severity.LOW, "confidence": 1})
    assert calculate_risk([], weights) == 0
    assert calculate_risk([FINDING], weights) == pytest.approx(0.315)
    expected = 1 - (1 - 0.315) * (1 - 0.05)
    assert calculate_risk([FINDING, low], weights) == pytest.approx(expected)
    assert calculate_risk([low, FINDING], weights) == pytest.approx(expected)


def test_custom_weights() -> None:
    """Use supplied weights and preserve small nonzero risks."""
    assert calculate_risk([FINDING], RiskWeights(high=0)) == 0
    assert calculate_risk([FINDING], RiskWeights(high=0.5)) == pytest.approx(0.45)
    assert calculate_risk([FINDING], RiskWeights(high=1e-20)) > 0
    zero = FINDING.model_copy(update={"confidence": 0.0})
    assert calculate_risk([zero], RiskWeights()) == 0


def test_monotonicity() -> None:
    """Keep the risk monotonic and below one for large reviews."""
    values = [calculate_risk([FINDING] * n, RiskWeights()) for n in (0, 1, 2, 20, 2000)]
    assert values == sorted(values)
    assert 0.99 < values[-1] < 1

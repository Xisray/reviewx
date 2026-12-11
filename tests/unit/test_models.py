"""Validation of review inputs, provider output and service results."""

import json

import pytest
from pydantic import ValidationError

from reviewx.domain.models import (
    Language,
    LLMResponse,
    ReviewCommand,
    ReviewMeta,
    ReviewResult,
    Severity,
)

COMMAND = {"diff": "+x = 1\n", "model": "test", "provider": "openai", "api_key": "test-key"}
COMMENT = {
    "file": "app.py",
    "line": 1,
    "severity": "high",
    "category": "bug",
    "message": "Missing check",
    "confidence": 0.9,
}
META = {"provider": "anthropic", "model": "test", "chunks": 2, "attempts": 3, "dropped_comments": 0}


def test_command_privacy() -> None:
    """Keep the original diff intact and exclude the key from serialization."""
    command = ReviewCommand.model_validate(COMMAND)
    assert command.language is Language.PYTHON
    assert command.diff == COMMAND["diff"]
    assert command.api_key.get_secret_value() == COMMAND["api_key"]
    assert COMMAND["api_key"] not in repr(command)
    assert "diff=" not in repr(command)
    assert "api_key" not in command.model_dump()
    assert COMMAND["api_key"] not in command.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        {"diff": ""},
        {"model": ""},
        {"model": "a" * 101},
        {"provider": "custom"},
        {"language": "java"},
        {"api_key": ""},
        {"base_url": "http://example.org"},
    ],
)
def test_invalid_command(change: dict[str, str]) -> None:
    """Reject unsupported inputs without echoing credentials in error text."""
    with pytest.raises(ValidationError) as error:
        ReviewCommand.model_validate(COMMAND | change)
    assert COMMAND["api_key"] not in str(error.value)


@pytest.mark.parametrize("score", [0, 0.5, 1])
def test_review_result(score: float) -> None:
    """Accept JSON arrays, optional suggestions and both score bounds."""
    response = LLMResponse.model_validate_json(
        json.dumps({"comments": [COMMENT | {"confidence": score}]})
    )
    assert response.comments[0].severity is Severity.HIGH
    assert response.comments[0].suggestion is None
    result = ReviewResult(
        comments=response.comments,
        annotated_diff="+x",
        risk_score=score,
        meta=ReviewMeta.model_validate(META),
    )
    assert result.model_dump(mode="json")["comments"][0]["confidence"] == score


@pytest.mark.parametrize(
    "change",
    [
        {"line": 0},
        {"line": True},
        {"line": "1"},
        {"file": ""},
        {"message": " "},
        {"severity": "fatal"},
        {"category": "other"},
        {"extra": "data"},
        {"confidence": -0.1},
        {"confidence": 1.1},
        {"confidence": "1"},
        {"confidence": True},
        {"confidence": float("nan")},
    ],
)
def test_invalid_comment(change: dict[str, object]) -> None:
    """Reject malformed findings before checking diff locations."""
    with pytest.raises(ValidationError):
        LLMResponse.model_validate({"comments": [COMMENT | change]})


@pytest.mark.parametrize("change", [{"chunks": 0}, {"attempts": 1}, {"dropped_comments": -1}])
def test_invalid_counters(change: dict[str, int]) -> None:
    """Reject inconsistent totals."""
    with pytest.raises(ValidationError):
        ReviewMeta.model_validate(META | change)

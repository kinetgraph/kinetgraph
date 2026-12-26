# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The redaction and projection guards of the solution promoter (ADR-010 §2.6)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from kntgraph.agents.knowledge.solution_projector import SolutionProjector
from kntgraph.agents.memory.solutions._promoter_helpers import redact_candidate
from kntgraph.agents.memory.solutions._values import (
    Action,
    Outcome,
    Problem,
    SolutionCandidate,
)


def _candidate() -> SolutionCandidate:
    """A minimal valid candidate with text and params to redact."""
    return SolutionCandidate(
        problem=Problem(fingerprint="fp-1", text="ACME 12.345.678/0001-95"),
        action=Action(
            request_event_id="req-1",
            tool_name="emit",
            params_fingerprint="pf-1",
            params={"cnpj": "12.345.678/0001-95"},
        ),
        outcome=Outcome(status="completed"),
        source_agent_id="agent-1",
    )


class _Promoter:
    """The promoter surface ``redact_candidate`` reads: its redactor."""

    def __init__(self, redactor: Any) -> None:
        self._redactor = redactor


@pytest.mark.asyncio
async def test_a_redactor_that_returns_a_string_for_params_is_coerced_to_a_dict() -> (
    None
):
    """A redactor that walked a string returns a string; params stay a dict."""

    async def _redactor(payload: Any) -> Any:
        if isinstance(payload, str):
            return SimpleNamespace(redacted="ACME <PII:id>")
        return SimpleNamespace(redacted="12.345.678/0001-95 redacted")

    redacted = await redact_candidate(_Promoter(_redactor), _candidate())

    assert redacted is not None
    assert redacted.problem.text == "ACME <PII:id>"
    assert redacted.action.params == {"value": "12.345.678/0001-95 redacted"}


def test_the_projector_refuses_a_non_positive_query_timeout() -> None:
    """A per-query timeout must bound the worker time, so it must be positive."""
    with pytest.raises(ValueError, match="query_timeout_seconds must be > 0"):
        SolutionProjector(
            client=object(),  # type: ignore[arg-type]
            embedding=object(),  # type: ignore[arg-type]
            query_timeout_seconds=0,
        )

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The constructor and event-filter guards of the solution-memory systems.

Each guard is a refusal that must happen at construction or on the first
tick, not silently later: a negative confidence, an empty tenant, a
threshold below one, an event that is not a candidate.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from kntgraph.agents.memory.solution_extractor import SolutionExtractorSystem
from kntgraph.agents.memory.solution_lookup import SolutionLookupSystem
from kntgraph.agents.memory.solution_promoter import SolutionPromoterSystem
from kntgraph.agents.memory.solution_review_publisher import (
    SolutionReviewPublisherSystem,
)
from kntgraph.agents.memory.solutions._extractor_helpers import _looks_like_cnpj
from kntgraph.agents.memory.solutions._values import (
    Action,
    Outcome,
    Problem,
    SolutionCandidate,
)
from kntgraph.core._typing import JsonValue
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext


class _Queue:
    """A review queue that accepts everything."""

    def publish(self, entry: Mapping[str, JsonValue]) -> bool:
        return True


class _Projector:
    """A projector that accepts every candidate."""

    async def upsert(self, candidate: SolutionCandidate) -> int:
        return 4


def _redactor() -> object:
    """The real level-1 redactor (regex only, no external dependency)."""
    from kntgraph.agents.tools.pii import PiiRedactionTool

    return PiiRedactionTool(level=1).redact


def _candidate(confidence: int) -> SolutionCandidate:
    """A minimal valid candidate with the given confidence."""
    return SolutionCandidate(
        problem=Problem(fingerprint="fp-1"),
        action=Action(
            request_event_id="req-1",
            tool_name="emit",
            params_fingerprint="pf-1",
        ),
        outcome=Outcome(status="completed"),
        source_agent_id="agent-1",
        confidence=confidence,
    )


def _other_event() -> Event:
    """An event that is not a solution candidate."""
    return Event.create(
        event_type="tool.emit.completed",
        agent_id="agent-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={},
    )


def test_a_negative_confidence_is_rejected() -> None:
    """A candidate's confidence cannot go below zero."""
    with pytest.raises(ValueError, match="confidence must be >= 0"):
        _candidate(-1)


def test_the_review_publisher_refuses_an_empty_tenant() -> None:
    """A publisher without a tenant cannot route anything."""
    with pytest.raises(ValueError, match="tenant_id must be set"):
        SolutionReviewPublisherSystem(tenant_id="", review_queue=_Queue())


def test_the_review_publisher_refuses_a_threshold_below_one() -> None:
    """A threshold below one would send every candidate to review."""
    with pytest.raises(ValueError, match="review_threshold must be >= 1"):
        SolutionReviewPublisherSystem(
            tenant_id="t-1",
            review_queue=_Queue(),
            review_threshold=0,
        )


def test_the_review_publisher_ignores_other_events() -> None:
    """An event that is not a candidate is not published."""
    system = SolutionReviewPublisherSystem(tenant_id="t-1", review_queue=_Queue())

    assert system([_other_event()]) == []


def test_the_promoter_refuses_an_empty_tenant() -> None:
    """A promoter without a tenant cannot write to the graph."""
    with pytest.raises(ValueError, match="tenant_id must be set"):
        SolutionPromoterSystem(
            tenant_id="",
            projector=_Projector(),  # type: ignore[arg-type]
            redactor=_redactor(),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_the_promoter_ignores_other_events() -> None:
    """An event that is not a candidate is not upserted."""
    system = SolutionPromoterSystem(
        tenant_id="t-1",
        projector=_Projector(),  # type: ignore[arg-type]
        redactor=_redactor(),  # type: ignore[arg-type]
    )

    assert await system([_other_event()]) == []


def test_the_extractor_refuses_a_bump_threshold_below_one() -> None:
    """A cross-agent bump threshold below one is meaningless."""
    with pytest.raises(ValueError, match="bump_min_agents must be >= 1"):
        SolutionExtractorSystem(bump_min_agents=0)


def test_the_lookup_refuses_a_confidence_floor_below_one() -> None:
    """A confidence floor below one would accept every solution."""
    with pytest.raises(ValueError, match="min_confidence must be >= 1"):
        SolutionLookupSystem(
            solution_store=object(),  # type: ignore[arg-type]
            min_confidence=0,
        )


def test_a_name_without_fourteen_digits_is_not_a_cnpj() -> None:
    """A date or a short id is not a CNPJ."""
    assert _looks_like_cnpj("2024-05-12") is False
    assert _looks_like_cnpj("NF-00123") is False

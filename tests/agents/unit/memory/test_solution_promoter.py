# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``SolutionPromoterSystem`` — the single promotion path (ADR-095).

The promoter consumes ``solution.candidate_extracted`` events, rebuilds
the candidate, redacts it (fail-closed) and hands it to the projector
(fail-soft). The tests drive each outcome: written, blocked by the PII
gate, failed in the projector, ignored, and the cumulative stats.
"""

from __future__ import annotations

import importlib

import pytest

from kntgraph.agents.memory.solution_promoter import (
    PromoteStats,
    SolutionPromoterSystem,
)
from kntgraph.agents.memory.solutions import SolutionCandidate
from kntgraph.agents.tools.pii import PiiRedactionTool
from kntgraph.core.event import CorrelationContext, Event


def _candidate_event(
    *,
    agent_id: str = "agent-1",
    request_event_id: str = "req-1",
    tool_name: str = "emit",
    params: dict[str, str] | None = None,
    completion_status: str = "completed",
    result: dict[str, str] | None = None,
) -> Event:
    """A ``solution.candidate_extracted`` event as the extractor emits it."""
    data: dict[str, object] = {
        "request_event_id": request_event_id,
        "tool_name": tool_name,
        "params": params if params is not None else {"cnpj": "12.345.678/0001-95"},
        "requested_at": "2026-12-26T12:00:00+00:00",
        "completion_status": completion_status,
        "latency_ms": 12.5,
        "cross_agent_count": 2,
    }
    if result is not None:
        data["result"] = result
    return Event.create(
        event_type="solution.candidate_extracted",
        agent_id=agent_id,
        event_class="domain",
        data=data,  # type: ignore[arg-type]
        correlation=CorrelationContext.new(),
    )


def _other_event() -> Event:
    """An event that is not a solution candidate."""
    return Event.create(
        event_type="tool.emit.completed",
        agent_id="agent-1",
        event_class="domain",
        data={},
        correlation=CorrelationContext.new(),
    )


class _RecordingProjector:
    """A projector that records every candidate it was asked to write."""

    def __init__(self) -> None:
        self.candidates: list[SolutionCandidate] = []

    async def upsert(self, candidate: SolutionCandidate) -> int:
        self.candidates.append(candidate)
        return 4


class _FailingProjector:
    """A projector whose graph is down."""

    async def upsert(self, candidate: SolutionCandidate) -> int:
        raise ConnectionError("falkordb down")


class _FailingRedactor:
    """A redactor whose PII tool is down."""

    async def __call__(self, payload: object) -> object:
        raise RuntimeError("pii tool down")


def _system(
    projector: object, redactor: object | None = None
) -> SolutionPromoterSystem:
    """A promoter wired to ``projector`` and the real level-1 redactor."""
    return SolutionPromoterSystem(
        tenant_id="t-1",
        projector=projector,  # type: ignore[arg-type]
        redactor=redactor or PiiRedactionTool(level=1).redact,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_no_events_emits_nothing() -> None:
    """An empty batch writes nothing and emits nothing."""
    projector = _RecordingProjector()

    out = await _system(projector)([])

    assert out == []
    assert projector.candidates == []
    assert _system(projector).stats == PromoteStats()


@pytest.mark.asyncio
async def test_an_event_that_is_not_a_candidate_is_ignored() -> None:
    """Only ``solution.candidate_extracted`` events are promoted."""
    projector = _RecordingProjector()

    out = await _system(projector)([_other_event()])

    assert out == []
    assert projector.candidates == []


@pytest.mark.asyncio
async def test_a_candidate_is_redacted_and_then_written() -> None:
    """The projector sees the redacted candidate, never the raw one."""
    projector = _RecordingProjector()
    system = _system(projector)

    out = await system([_candidate_event()])

    assert [event.event_type for event in out] == ["solution.promoted"]
    assert out[0].data["status"] == "upserted"
    assert len(projector.candidates) == 1
    written = projector.candidates[0]
    assert written.action.tool_name == "emit"
    assert written.action.request_event_id == "req-1"
    assert written.confidence == 2
    assert written.outcome.status == "completed"
    # Level 1 redaction replaced the CNPJ in the params the graph sees.
    assert written.action.params["cnpj"] != "12.345.678/0001-95"
    assert system.stats == PromoteStats(upserts=1)


@pytest.mark.asyncio
async def test_a_failing_redactor_blocks_the_candidate() -> None:
    """Fail-closed: nothing is written and the candidate is counted."""
    projector = _RecordingProjector()
    system = _system(projector, _FailingRedactor())

    out = await system([_candidate_event()])

    assert out[0].data["status"] == "pii_blocked"
    assert projector.candidates == []
    assert system.stats == PromoteStats(pii_blocked=1)


@pytest.mark.asyncio
async def test_a_failing_projector_is_counted_and_the_pump_continues() -> None:
    """Fail-soft: one failed write does not abort the others."""
    system = _system(_FailingProjector())

    out = await system(
        [
            _candidate_event(request_event_id="req-1"),
            _candidate_event(request_event_id="req-2"),
        ]
    )

    assert [event.data["status"] for event in out] == ["failed", "failed"]
    assert system.stats == PromoteStats(failed=2)


@pytest.mark.asyncio
async def test_the_cumulative_stats_add_up_across_pumps() -> None:
    """Stats are cumulative across pumps, per outcome."""
    projector = _RecordingProjector()
    system = _system(projector)

    await system([_candidate_event(request_event_id="req-1")])
    await system([_candidate_event(request_event_id="req-2")])

    assert system.stats == PromoteStats(upserts=2)
    assert system.stats.total == 2


def test_an_empty_tenant_is_refused() -> None:
    """A promoter without a tenant cannot route anything."""
    with pytest.raises(ValueError, match="tenant_id must be set"):
        SolutionPromoterSystem(
            tenant_id="",
            projector=_RecordingProjector(),  # type: ignore[arg-type]
            redactor=PiiRedactionTool(level=1).redact,  # type: ignore[arg-type]
        )


def test_the_adapter_surface_is_gone() -> None:
    """The bus-driven adapter left no re-export behind (ADR-095 §3)."""
    memory = importlib.import_module("kntgraph.agents.memory")
    solutions = importlib.import_module("kntgraph.agents.memory.solutions")

    for name in ("SolutionPromoter", "SolutionPromotionBus"):
        assert not hasattr(memory, name)
        assert not hasattr(solutions, name)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("kntgraph.agents.memory.solutions._promoter")

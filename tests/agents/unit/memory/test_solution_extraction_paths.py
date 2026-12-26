# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The extraction paths of the solution-memory systems (ADR-034, ADR-010 §2.6).

``SolutionExtractorSystem`` decides which completed tool calls become
candidates and how many agents saw the same call; ``SolutionExtractor``
builds the candidate itself. The tests here drive the paths the
registration tests leave open: an evicted request, a tool outside the
allow-list, the three cross-agent skips, a completion without a result,
the entity-extractor validation, ``with_allowlist``, the confidence
bump, the three ``_build_candidate`` refusals, and the tag heuristics.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from kntgraph.agents.memory.solution_extractor import SolutionExtractorSystem
from kntgraph.agents.memory.solutions._extractor import SolutionExtractor
from kntgraph.agents.memory.solutions._extractor_helpers import (
    _entities_to_tags,
    _looks_like_cnpj,
)
from kntgraph.core._typing import JsonValue
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import AgentView, World
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest
from kntgraph.knowledge.extraction.base import Entity
from kntgraph.knowledge.extraction.heuristic import HeuristicEntityExtractor
from kntgraph.testing.world_builder import AgentViewBuilder, WorldBuilder

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _request(
    request_event_id: str,
    *,
    tool_name: str = "emit",
    params: dict[str, JsonValue] | None = None,
    agent_id: str = "agent-1",
) -> ToolCallRequest:
    """A tool request in the ``tool_requests`` slot."""
    return ToolCallRequest(
        request_event_id=request_event_id,
        tool_name=tool_name,
        agent_id=agent_id,
        params=params if params is not None else {"cnpj": "1"},
        requested_at=NOW,
        expires_at=NOW,
    )


def _completion(
    request_event_id: str,
    *,
    status: str = "completed",
    result: dict[str, JsonValue] | None = None,
    error: str | None = None,
) -> ToolCallCompletion:
    """A tool completion in the ``tool_completions`` slot."""
    return ToolCallCompletion(
        request_event_id=request_event_id,
        status=status,
        result=result,
        error=error,
    )


def _view(
    agent_id: str,
    *,
    requests: tuple[ToolCallRequest, ...] = (),
    completions: tuple[ToolCallCompletion, ...] = (),
) -> AgentView:
    """An agent view carrying the two tool slots."""
    builder = AgentViewBuilder(agent_id).with_last_event_id(str(uuid4()))
    for request in requests:
        builder = builder.with_tool_request(request)
    for completion in completions:
        builder = builder.with_tool_completion(completion.request_event_id, completion)
    return builder.build()


def _world(*views: AgentView) -> World:
    """A world holding ``views``, with the storage kept in sync."""
    builder = WorldBuilder()
    for view in views:
        builder = builder.with_agent(view)
    return builder.build()


def _event(
    event_type: str,
    *,
    agent_id: str = "agent-1",
    data: dict[str, JsonValue] | None = None,
) -> Event:
    """A domain event with a stable shape for the extractor."""
    return Event.create(
        event_type=event_type,
        agent_id=agent_id,
        event_class="domain",
        data=dict(data or {}),
        correlation=CorrelationContext.new(),
    )


# ---------------------------------------------------------------------------
# SolutionExtractorSystem
# ---------------------------------------------------------------------------


def test_a_completion_whose_request_was_evicted_is_skipped() -> None:
    """Without the request there is no tool name or params to match on."""
    view = _view("agent-1", completions=(_completion("req-1"),))

    assert SolutionExtractorSystem()(_world(view)) == []


def test_a_tool_outside_the_allow_list_is_skipped() -> None:
    """The allow-list filters the candidate before the cross-agent count."""
    view = _view(
        "agent-1",
        requests=(_request("req-1", tool_name="emit"),),
        completions=(_completion("req-1"),),
    )
    system = SolutionExtractorSystem(tool_allowlist=frozenset({"other"}))

    assert system(_world(view)) == []


def test_only_another_agents_matching_completed_call_counts() -> None:
    """A different tool, different params or an unfinished call does not count."""
    mine = _view(
        "agent-1",
        requests=(_request("req-1"),),
        completions=(_completion("req-1"),),
    )
    theirs = _view(
        "agent-2",
        requests=(
            _request("req-2", tool_name="other", agent_id="agent-2"),
            _request("req-3", params={"cnpj": "2"}, agent_id="agent-2"),
            _request("req-4", agent_id="agent-2"),
        ),
        completions=(
            _completion("req-2"),
            _completion("req-3"),
            _completion("req-4", status="failed", error="boom"),
        ),
    )

    events = SolutionExtractorSystem()(_world(mine, theirs))

    mine_events = [event for event in events if event.agent_id == "agent-1"]
    assert len(mine_events) == 1
    # Only agent-1 itself matched: the other agent's calls differ in tool,
    # in params, or never completed.
    assert mine_events[0].data["cross_agent_count"] == 1
    assert not any(event.data["request_event_id"] == "req-4" for event in events)


def test_a_completion_without_a_result_carries_its_error() -> None:
    """A completion with no result payload omits ``result`` and keeps ``error``."""
    view = _view(
        "agent-1",
        requests=(_request("req-1"),),
        completions=(_completion("req-1", result=None, error="boom"),),
    )

    events = SolutionExtractorSystem()(_world(view))

    assert len(events) == 1
    assert "result" not in events[0].data
    assert events[0].data["error"] == "boom"


# ---------------------------------------------------------------------------
# SolutionExtractor
# ---------------------------------------------------------------------------


def test_the_default_entity_extractor_is_the_heuristic_one() -> None:
    """``None`` means "use the heuristic extractor", not "no extractor"."""
    extractor = SolutionExtractor()

    assert isinstance(extractor.entity_extractor, HeuristicEntityExtractor)


def test_a_real_entity_extractor_is_accepted() -> None:
    """An object that satisfies the protocol is stored as given."""
    given = HeuristicEntityExtractor()

    assert SolutionExtractor(entity_extractor=given).entity_extractor is given


def test_a_foreign_entity_extractor_is_rejected() -> None:
    """An object that does not satisfy the protocol fails at construction."""
    with pytest.raises(TypeError, match="entity_extractor must implement"):
        SolutionExtractor(entity_extractor=object())  # type: ignore[arg-type]


def test_with_allowlist_returns_self_when_nothing_changes() -> None:
    """Re-applying the same allow-list does not rebuild the extractor."""
    extractor = SolutionExtractor().with_allowlist(["emit"])

    assert extractor.with_allowlist(["emit"]) is extractor
    assert extractor.with_allowlist(None) is not extractor


def test_bump_confidence_raises_a_candidate_seen_by_another_agent() -> None:
    """Two agents with the same (problem, params) pair bump the confidence."""
    extractor = SolutionExtractor()
    request_a = _event("tool.emit.requested", agent_id="agent-1", data={"cnpj": "1"})
    result_a = _event(
        "tool.emit.completed", agent_id="agent-1", data={"result": {"ok": True}}
    )
    request_b = _event("tool.emit.requested", agent_id="agent-2", data={"cnpj": "1"})
    candidate = extractor._build_candidate("agent-1", request_a, result_a)
    assert candidate is not None

    bumped = extractor.bump_confidence(
        [candidate], [request_a, request_b], min_agents=2
    )

    assert [c.confidence for c in bumped] == [2]


def test_build_candidate_refuses_a_pair_that_is_not_request_then_result() -> None:
    """The three refusals: not a request, not a terminal result, no tool name."""
    extractor = SolutionExtractor()
    request = _event("tool.emit.requested", data={"cnpj": "1"})
    result = _event("tool.emit.completed", data={"result": {}})

    assert extractor._build_candidate("agent-1", result, result) is None
    assert extractor._build_candidate("agent-1", request, request) is None
    nameless = _event("tool..requested", data={"cnpj": "1"})
    assert extractor._build_candidate("agent-1", nameless, result) is None


# ---------------------------------------------------------------------------
# Tag heuristics
# ---------------------------------------------------------------------------


def test_entities_become_the_default_tags() -> None:
    """An id shaped like a CNPJ, an org, a 2-letter location, a date, a money."""
    entities = [
        Entity(name="12.345.678/0001-95", type="id"),
        Entity(name="acme", type="org"),
        Entity(name="sp", type="location"),
        Entity(name="2024-05-12", type="date"),
        Entity(name="1500.00", type="money"),
    ]

    assert _entities_to_tags(entities) == {
        "cnpj": "12.345.678/0001-95",
        "supplier": "acme",
        "uf": "SP",
        "date": "2024-05-12",
        "amount": "1500.00",
    }


def test_a_sequence_allowlist_is_normalised_to_a_frozenset() -> None:
    """The field accepts a sequence and stores a frozenset."""
    extractor = SolutionExtractor(allowlist=["emit"])  # type: ignore[arg-type]

    assert extractor.allowlist == frozenset({"emit"})


def test_bump_confidence_returns_the_candidates_untouched_below_the_threshold() -> None:
    """A candidate seen by a single agent is not bumped."""
    extractor = SolutionExtractor()
    request = _event("tool.emit.requested", agent_id="agent-1", data={"cnpj": "1"})
    result = _event("tool.emit.completed", agent_id="agent-1", data={"result": {}})
    candidate = extractor._build_candidate("agent-1", request, result)
    assert candidate is not None

    bumped = extractor.bump_confidence([candidate], [request], min_agents=2)

    assert bumped == [candidate]


def test_bump_confidence_short_circuits_without_candidates_or_threshold() -> None:
    """An empty candidate list or a threshold below two returns as-is."""
    extractor = SolutionExtractor()

    assert extractor.bump_confidence([], [], min_agents=2) == []
    assert extractor.bump_confidence([], [], min_agents=1) == []


def test_bump_confidence_ignores_events_that_are_not_requests() -> None:
    """Only ``.requested`` events feed the cross-agent index."""
    extractor = SolutionExtractor()
    request = _event("tool.emit.requested", agent_id="agent-1", data={"cnpj": "1"})
    result = _event("tool.emit.completed", agent_id="agent-1", data={"result": {}})
    other_request = _event(
        "tool.emit.requested", agent_id="agent-2", data={"cnpj": "1"}
    )
    candidate = extractor._build_candidate("agent-1", request, result)
    assert candidate is not None

    bumped = extractor.bump_confidence(
        [candidate], [request, other_request, result], min_agents=2
    )

    assert [c.confidence for c in bumped] == [2]


def test_build_candidate_refuses_a_tool_outside_the_allowlist() -> None:
    """The allow-list filters the candidate at build time."""
    extractor = SolutionExtractor().with_allowlist(["other"])
    request = _event("tool.emit.requested", data={"cnpj": "1"})
    result = _event("tool.emit.completed", data={"result": {}})

    assert extractor._build_candidate("agent-1", request, result) is None


def test_build_candidate_records_a_failed_outcome() -> None:
    """A ``.failed`` result yields the failed status and the error message."""
    extractor = SolutionExtractor()
    request = _event("tool.emit.requested", data={"cnpj": "1"})
    result = _event("tool.emit.failed", data={"error": "boom"})

    candidate = extractor._build_candidate("agent-1", request, result)

    assert candidate is not None
    assert candidate.outcome.status == "failed"
    assert candidate.outcome.error_message == "boom"
    assert candidate.outcome.result_signature == ""


def test_a_fourteen_digit_string_is_a_cnpj() -> None:
    """Fourteen digits with only CNPJ punctuation is the accepted shape."""
    assert _looks_like_cnpj("12.345.678/0001-95") is True

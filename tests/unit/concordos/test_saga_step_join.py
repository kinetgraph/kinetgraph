# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The step ↔ completion join (ADR-034, ADR-069 §11.18.2).

A step's tool request carries the step's own name, so two steps that
share a tool cannot read each other's completion: the forward path
joins on ``step_name``, the compensation path on ``compensating_step``,
through one helper. A slot whose requests carry no step param -- a view
assembled by hand, or an event written before the param existed -- falls
back to the tool name.
"""

from __future__ import annotations

from datetime import UTC, datetime

from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _saga() -> WorkflowSagaConcordo:
    """Two steps sharing one forward tool and one compensation tool."""
    return WorkflowSagaConcordo(
        config=SagaConfig(
            name="S",
            steps=(
                SagaStepConfig(name="a", tool_name="T", compensate_tool="R"),
                SagaStepConfig(name="b", tool_name="T", compensate_tool="R"),
            ),
        )
    )


def _progress(
    *,
    current_step: str = "b",
    direction: str = "forward",
    stack: tuple[str, ...] = (),
) -> SagaProgressComponent:
    """Progress for the second step in flight (or compensating ``stack``)."""
    return SagaProgressComponent(
        saga_id="s1",
        saga_name="S",
        current_step=current_step,
        direction=direction,
        step_order=("a", "b"),
        step_states={"a": "completed", "b": "in_flight"},
        step_results={"a": {"from": "A"}},
        compensate_stack=stack,
        started_at=NOW,
    )


def _request(event_id: str, tool_name: str, **params: str) -> ToolCallRequest:
    """A tool request carrying ``saga_id`` plus the given step params."""
    return ToolCallRequest(
        request_event_id=event_id,
        tool_name=tool_name,
        agent_id="order-1",
        params={"saga_id": "s1", **params},
        requested_at=NOW,
        expires_at=NOW,
    )


def _completion(request_event_id: str, result: dict[str, str]) -> ToolCallCompletion:
    """A successful completion for ``request_event_id``."""
    return ToolCallCompletion(
        request_event_id=request_event_id,
        status="completed",
        result=result,
        completed_at=NOW,
    )


def _run(
    progress: SagaProgressComponent,
    trigger_type: str,
    *,
    requests: tuple[ToolCallRequest, ...] = (),
    completions: tuple[ToolCallCompletion, ...] = (),
) -> list[Event]:
    """Run the saga system for one trigger on a view with the given slots."""
    builder = (
        AgentViewBuilder("order-1")
        .with_component(progress)
        .with_trigger(trigger_type, data={"saga_id": "s1"})
    )
    for request in requests:
        builder = builder.with_tool_request(request)
    for completion in completions:
        builder = builder.with_tool_completion(completion.request_event_id, completion)
    return run_system(
        _saga().systems[0],
        WorldBuilder().with_agent(builder.build()).build(),
        correlation=CorrelationContext.new(),
    )


def test_two_steps_sharing_a_tool_read_their_own_completion() -> None:
    """Step ``b``'s result comes from ``b``'s request, not from ``a``'s."""
    events = _run(
        _progress(),
        "tool.T.completed",
        requests=(
            _request("req-a", "T", step_name="a"),
            _request("req-b", "T", step_name="b"),
        ),
        completions=(
            _completion("req-a", {"from": "A"}),
            _completion("req-b", {"from": "B"}),
        ),
    )

    completed = next(
        event for event in events if event.event_type == "saga.S.step_completed"
    )
    assert completed.data["step_name"] == "b"
    assert completed.data["step_results"] == {"a": {"from": "A"}, "b": {"from": "B"}}


def test_a_request_without_a_step_name_falls_back_to_the_tool_name() -> None:
    """A slot whose requests carry no ``step_name`` still joins by tool."""
    events = _run(
        _progress(current_step="a"),
        "tool.T.completed",
        requests=(_request("req-a", "T"),),
        completions=(_completion("req-a", {"from": "A"}),),
    )

    completed = next(
        event for event in events if event.event_type == "saga.S.step_completed"
    )
    assert completed.data["step_name"] == "a"


def test_a_request_naming_another_step_is_not_matched() -> None:
    """A request that names step ``a`` is not step ``b``'s completion."""
    events = _run(
        _progress(),
        "tool.T.completed",
        requests=(_request("req-a", "T", step_name="a"),),
        completions=(_completion("req-a", {"from": "A"}),),
    )

    assert events == []


def test_the_forward_request_carries_the_step_name() -> None:
    """The dispatched request names its step, so the join can find it."""
    events = _run(
        _progress(current_step=""),
        "saga.S.started",
    )

    request = next(event for event in events if event.event_type == "tool.T.requested")
    assert request.data["params"]["step_name"] == "a"


def test_two_steps_sharing_a_compensation_tool_read_their_own_completion() -> None:
    """A compensation completion is attributed to the step that owns it."""
    events = _run(
        _progress(direction="compensating", stack=("a", "b")),
        "tool.R.completed",
        requests=(
            _request("comp-a", "R", compensating_step="a"),
            _request("comp-b", "R", compensating_step="b"),
        ),
        completions=(_completion("comp-a", {"released": True}),),
    )

    types = [event.event_type for event in events]
    assert "saga.S.a.compensated" in types
    assert "saga.S.b.compensated" not in types
    assert "saga.S.compensated" not in types

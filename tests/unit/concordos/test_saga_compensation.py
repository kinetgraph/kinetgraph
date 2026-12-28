# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Compensation completion in WorkflowSagaConcordo (ADR-069 §11.18.2).

While a saga is compensating, a ``tool.*`` event is the rollback's own
outcome, never a forward step's. A compensation tool that completes
emits ``saga.<name>.<step>.compensated`` (the marker the fold
projection already reads) and, when the stack empties,
``saga.<name>.compensated``. A compensation tool that fails or times
out routes to ``compensation_failed`` and the DLQ.
"""

from __future__ import annotations

from datetime import UTC, datetime

from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaProjection,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

FIXED_NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _saga() -> WorkflowSagaConcordo:
    """A two-step saga whose steps both carry a compensation tool."""
    return WorkflowSagaConcordo(
        config=SagaConfig(
            name="OrderFulfilment",
            steps=(
                SagaStepConfig(
                    name="reserve",
                    tool_name="reserve_inventory",
                    compensate_tool="release_inventory",
                ),
                SagaStepConfig(
                    name="charge",
                    tool_name="charge_payment",
                    compensate_tool="refund_payment",
                ),
            ),
        )
    )


def _compensating(stack: tuple[str, ...]) -> SagaProgressComponent:
    """Progress in the ``compensating`` direction with ``stack`` pending."""
    return SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step="charge",
        direction="compensating",
        step_order=("reserve", "charge"),
        step_states={"reserve": "completed", "charge": "failed"},
        step_results={},
        compensate_stack=stack,
        started_at=FIXED_NOW,
    )


def _run(
    progress: SagaProgressComponent,
    trigger_type: str,
    *,
    completed_step: str | None = None,
) -> list[Event]:
    """Run the saga system for one trigger on an agent carrying ``progress``.

    The pending compensations' requests are in the slot, as they are in
    production: ``begin_compensation`` dispatched one per step, and the
    completion join reads the one that names its step. ``completed_step``
    is the step whose compensation tool has just completed.
    """
    view = (
        AgentViewBuilder("order-1")
        .with_component(progress)
        .with_trigger(trigger_type, data={"saga_id": "saga-1"})
    )
    for step_name in progress.compensate_stack:
        view = view.with_tool_request(_compensation_request(step_name))
    if completed_step is not None:
        view = view.with_tool_completion(
            f"comp-{completed_step}",
            ToolCallCompletion(
                request_event_id=f"comp-{completed_step}",
                status="completed",
                result={"released": True},
                completed_at=FIXED_NOW,
            ),
        )
    return run_system(
        _saga().systems[0],
        WorldBuilder().with_agent(view.build()).build(),
        correlation=CorrelationContext.new(),
    )


def _compensation_request(step_name: str) -> ToolCallRequest:
    """The compensation request ``begin_compensation`` dispatched for a step."""
    return ToolCallRequest(
        request_event_id=f"comp-{step_name}",
        tool_name="release_inventory" if step_name == "reserve" else "refund_payment",
        agent_id="order-1",
        params={"saga_id": "saga-1", "compensating_step": step_name},
        requested_at=FIXED_NOW,
        expires_at=FIXED_NOW,
    )


def test_last_compensation_completes_the_saga() -> None:
    """The final compensation emits the per-step marker and the saga's own."""
    events = _run(
        _compensating(("reserve",)),
        "tool.release_inventory.completed",
        completed_step="reserve",
    )

    types = [event.event_type for event in events]
    assert "saga.OrderFulfilment.reserve.compensated" in types
    assert "saga.OrderFulfilment.compensated" in types
    assert "saga.OrderFulfilment.step_completed" not in types
    assert not any(event_type.startswith("tool.") for event_type in types)


def test_intermediate_compensation_does_not_complete_the_saga() -> None:
    """A compensation with steps still pending emits only the per-step marker."""
    events = _run(
        _compensating(("reserve", "charge")),
        "tool.refund_payment.completed",
        completed_step="charge",
    )

    types = [event.event_type for event in events]
    assert "saga.OrderFulfilment.charge.compensated" in types
    assert "saga.OrderFulfilment.compensated" not in types
    assert "saga.OrderFulfilment.step_completed" not in types


def test_compensation_timeout_routes_to_the_dlq() -> None:
    """A compensation tool that times out is a compensation failure."""
    events = _run(_compensating(("reserve",)), "tool.release_inventory.timed_out")

    types = [event.event_type for event in events]
    assert "saga.OrderFulfilment.compensation_failed" in types
    assert "saga.OrderFulfilment.dlq" in types
    assert "saga.OrderFulfilment.step_completed" not in types


def test_projection_marks_the_saga_compensated() -> None:
    """``saga.<name>.compensated`` folds into the ``compensated`` direction."""
    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("order-1").with_trigger("order.created").build())
        .build()
    )
    started = Event.create(
        event_type="saga.OrderFulfilment.started",
        agent_id="order-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={"saga_id": "saga-1"},
    )
    compensated = Event.create(
        event_type="saga.OrderFulfilment.compensated",
        agent_id="order-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={"saga_id": "saga-1"},
    )

    projected = SagaProjection(_saga().config)(world, [started, compensated])
    progress = projected.get_agent("order-1").get_component(SagaProgressComponent)

    assert progress is not None
    assert progress.direction == "compensated"


def test_late_tool_completion_after_compensation_is_ignored() -> None:
    """A tool event arriving after the rollback finished advances nothing."""
    progress = _compensating(())
    progress = SagaProgressComponent(
        saga_id=progress.saga_id,
        saga_name=progress.saga_name,
        current_step=progress.current_step,
        direction="compensated",
        step_order=progress.step_order,
        step_states=progress.step_states,
        step_results=progress.step_results,
        compensate_stack=progress.compensate_stack,
        started_at=progress.started_at,
    )

    events = _run(progress, "tool.charge_payment.completed")

    assert events == []

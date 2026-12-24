# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Gate 2 (RoleComponent.allowed_tools) enforcement in WorkflowSagaConcordo."""

from __future__ import annotations

from datetime import UTC, datetime

from kntgraph.concordos.saga import SagaConfig, SagaStepConfig, WorkflowSagaConcordo
from kntgraph.concordos.saga._components import SagaProgressComponent
from kntgraph.core.components.role import RoleComponent
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

FIXED_NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def _saga() -> WorkflowSagaConcordo:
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


def _progress(
    *,
    current_step: str = "",
    step_states: dict[str, str] | None = None,
    compensate_stack: tuple[str, ...] = (),
) -> SagaProgressComponent:
    return SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step=current_step,
        direction="forward",
        step_order=("reserve", "charge"),
        step_states=step_states or {},
        step_results={},
        compensate_stack=compensate_stack,
        started_at=FIXED_NOW,
    )


def test_saga_dispatch_blocks_tool_not_in_role_allowed_tools() -> None:
    """Gate 2 blocks a saga step whose tool is absent from RoleComponent."""
    saga_system = _saga().systems[0]
    view = (
        AgentViewBuilder("order-1")
        .with_component(
            RoleComponent(
                persona="fulfilment",
                instructions="",
                allowed_tools=["charge_payment"],
            )
        )
        .with_component(_progress())
        .with_trigger("saga.OrderFulfilment.started", data={"saga_id": "saga-1"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga_system, world, correlation=CorrelationContext.new())

    types = [e.event_type for e in out]
    assert "tool.reserve_inventory.requested" not in types
    denied = [e for e in out if e.event_type == "tool.reserve_inventory.failed"]
    assert len(denied) == 1
    assert denied[0].data["error"] == "permission_denied"
    assert denied[0].data["tool_name"] == "reserve_inventory"


def test_saga_dispatch_allows_tool_in_role_allowed_tools() -> None:
    """Gate 2 admits a saga step whose tool is listed in RoleComponent."""
    saga_system = _saga().systems[0]
    view = (
        AgentViewBuilder("order-1")
        .with_component(
            RoleComponent(
                persona="fulfilment",
                instructions="",
                allowed_tools=["reserve_inventory"],
            )
        )
        .with_component(_progress())
        .with_trigger("saga.OrderFulfilment.started", data={"saga_id": "saga-1"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga_system, world, correlation=CorrelationContext.new())

    types = [e.event_type for e in out]
    assert "tool.reserve_inventory.requested" in types
    assert "tool.reserve_inventory.failed" not in types


def test_saga_dispatch_is_permissive_without_role_component() -> None:
    """Without a RoleComponent, legacy permissive behaviour is preserved."""
    saga_system = _saga().systems[0]
    view = (
        AgentViewBuilder("order-1")
        .with_component(_progress())
        .with_trigger("saga.OrderFulfilment.started", data={"saga_id": "saga-1"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga_system, world, correlation=CorrelationContext.new())

    assert "tool.reserve_inventory.requested" in [e.event_type for e in out]


def test_saga_compensation_blocks_compensate_tool_not_in_role_allowed_tools() -> None:
    """Gate 2 also guards compensation tool dispatch."""
    saga_system = _saga().systems[0]
    view = (
        AgentViewBuilder("order-1")
        .with_component(
            RoleComponent(
                persona="fulfilment",
                instructions="",
                allowed_tools=["reserve_inventory", "charge_payment"],
            )
        )
        .with_component(
            _progress(
                current_step="charge",
                step_states={"reserve": "completed", "charge": "in_flight"},
                compensate_stack=("reserve",),
            )
        )
        .with_trigger(
            "saga.OrderFulfilment.timed_out",
            data={"saga_id": "saga-1"},
        )
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga_system, world, correlation=CorrelationContext.new())

    types = [e.event_type for e in out]
    assert "tool.release_inventory.requested" not in types
    denied = [e for e in out if e.event_type == "tool.release_inventory.failed"]
    assert len(denied) == 1
    assert denied[0].data["error"] == "permission_denied"
    assert denied[0].data["tool_name"] == "release_inventory"

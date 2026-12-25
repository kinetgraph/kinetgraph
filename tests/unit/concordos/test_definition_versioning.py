# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ADR-092: definition versioning and replay compatibility."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.concordos import Concordo, ConcordoCatalog
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaProjection,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

FIXED_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """Domain component for versioning tests."""

    status: str = "draft"


def _saga_cfg(
    *,
    version: str = "1.0",
    tool_name: str = "reserve_inventory",
    drain_only: bool = False,
    draining_versions: frozenset[str] = frozenset(),
) -> SagaConfig:
    return SagaConfig(
        name="OrderFulfilment",
        version=version,
        drain_only=drain_only,
        draining_versions=draining_versions,
        steps=(SagaStepConfig(name="reserve", tool_name=tool_name),),
    )


def test_version_defaults_and_rejects_blank_on_configs() -> None:
    """AgentDefinition, FSMConfig, and SagaConfig default to '1.0' and reject blanks."""
    fsm = FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {"go": FSMTransition(to="done")}},
        terminal=frozenset({"done"}),
    )
    saga = _saga_cfg()
    agent = AgentDefinition(name="checkout", persona=RoleSpec(persona="fulfilment"))

    assert fsm.version == "1.0"
    assert saga.version == "1.0"
    assert agent.version == "1.0"

    with pytest.raises(ValueError, match="version"):
        FSMConfig(
            component_type=OrderComponent,
            state_field="status",
            transitions={},
            version="   ",
        )
    with pytest.raises(ValueError, match="version"):
        _saga_cfg(version="")
    with pytest.raises(ValueError, match="version"):
        AgentDefinition(
            name="checkout",
            persona=RoleSpec(persona="fulfilment"),
            version="",
        )


def test_saga_projection_pins_definition_version_from_started_event() -> None:
    """SagaProjection records definition_version from saga.<name>.started."""
    cfg = _saga_cfg(version="2.0")
    projection = SagaProjection(cfg)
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
        data={"saga_id": "saga-1", "definition_version": "2.0"},
    )

    projected = projection(world, [started])
    view = projected.get_agent("order-1")
    assert view is not None
    progress = view.get_component(SagaProgressComponent)
    assert progress is not None
    assert progress.definition_version == "2.0"


def test_saga_projection_keeps_none_for_legacy_started_event() -> None:
    """Legacy started events without definition_version yield None."""
    cfg = _saga_cfg(version="2.0")
    projection = SagaProjection(cfg)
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

    projected = projection(world, [started])
    view = projected.get_agent("order-1")
    assert view is not None
    progress = view.get_component(SagaProgressComponent)
    assert progress is not None
    assert progress.definition_version is None


def test_saga_system_handles_legacy_unversioned_progress_transparently() -> None:
    """Active SagaSystem advances legacy progress with definition_version=None."""
    saga = WorkflowSagaConcordo(config=_saga_cfg(version="2.0"))
    progress = SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step="",
        direction="forward",
        step_order=("reserve",),
        step_states={},
        step_results={},
        compensate_stack=(),
        started_at=FIXED_NOW,
        definition_version=None,
    )
    view = (
        AgentViewBuilder("order-1")
        .with_component(progress)
        .with_trigger("saga.OrderFulfilment.started", data={"saga_id": "saga-1"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga.systems[0], world, correlation=CorrelationContext.new())
    assert "tool.reserve_inventory.requested" in [e.event_type for e in out]


def test_saga_system_emits_version_mismatch_on_unhandled_version() -> None:
    """An unhandled definition_version fails fast with saga.<name>.version_mismatch."""
    saga_v2 = WorkflowSagaConcordo(config=_saga_cfg(version="2.0"))
    progress_v0 = SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step="reserve",
        direction="forward",
        step_order=("reserve",),
        step_states={"reserve": "in_flight"},
        step_results={},
        compensate_stack=(),
        started_at=FIXED_NOW,
        definition_version="0.9",
    )
    view = (
        AgentViewBuilder("order-1")
        .with_component(progress_v0)
        .with_trigger("saga.OrderFulfilment.timed_out", data={"saga_id": "saga-1"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(saga_v2.systems[0], world, correlation=CorrelationContext.new())
    mismatch = [
        e for e in out if e.event_type == "saga.OrderFulfilment.version_mismatch"
    ]
    assert len(mismatch) == 1
    assert mismatch[0].data["expected_version"] == "2.0"
    assert mismatch[0].data["actual_version"] == "0.9"


def test_side_by_side_v1_drain_and_v2_active_coexist_cleanly() -> None:
    """v1 (drain_only) finishes in-flight v1 agents while v2 handles new starts."""
    saga_v1 = WorkflowSagaConcordo(
        config=_saga_cfg(version="1.0", tool_name="reserve_v1", drain_only=True)
    )
    saga_v2 = WorkflowSagaConcordo(
        config=_saga_cfg(
            version="2.0",
            tool_name="reserve_v2",
            draining_versions=frozenset({"1.0"}),
        )
    )

    # ConcordoCatalog keeps both because drain_only uses versioned name.
    assert saga_v1.name == "saga:OrderFulfilment@1.0"
    assert saga_v2.name == "saga:OrderFulfilment"
    catalog = ConcordoCatalog(cast(Concordo, saga_v1), cast(Concordo, saga_v2))
    assert len(catalog._concordos) == 2

    # New start: v1 (drain_only) ignores it; v2 dispatches reserve_v2.
    new_progress = SagaProgressComponent(
        saga_id="saga-new",
        saga_name="OrderFulfilment",
        current_step="",
        direction="forward",
        step_order=("reserve",),
        step_states={},
        step_results={},
        compensate_stack=(),
        started_at=FIXED_NOW,
        definition_version="2.0",
    )
    new_view = (
        AgentViewBuilder("order-new")
        .with_component(new_progress)
        .with_trigger(
            "saga.OrderFulfilment.started",
            data={"saga_id": "saga-new", "definition_version": "2.0"},
        )
        .build()
    )
    new_world = WorldBuilder().with_agent(new_view).build()
    assert (
        run_system(saga_v1.systems[0], new_world, correlation=CorrelationContext.new())
        == []
    )
    out_v2 = run_system(
        saga_v2.systems[0], new_world, correlation=CorrelationContext.new()
    )
    assert "tool.reserve_v2.requested" in [e.event_type for e in out_v2]

    # In-flight v1 agent: v2 yields silently (no version_mismatch); v1 handles it.
    v1_progress = SagaProgressComponent(
        saga_id="saga-old",
        saga_name="OrderFulfilment",
        current_step="reserve",
        direction="forward",
        step_order=("reserve",),
        step_states={"reserve": "in_flight"},
        step_results={},
        compensate_stack=(),
        started_at=FIXED_NOW,
        definition_version="1.0",
    )
    v1_view = (
        AgentViewBuilder("order-old")
        .with_component(v1_progress)
        .with_trigger("saga.OrderFulfilment.timed_out", data={"saga_id": "saga-old"})
        .build()
    )
    v1_world = WorldBuilder().with_agent(v1_view).build()
    assert (
        run_system(saga_v2.systems[0], v1_world, correlation=CorrelationContext.new())
        == []
    )
    out_v1 = run_system(
        saga_v1.systems[0], v1_world, correlation=CorrelationContext.new()
    )
    assert "saga.OrderFulfilment.compensating" in [e.event_type for e in out_v1]

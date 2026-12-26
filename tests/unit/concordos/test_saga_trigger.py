# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The saga's declared entry point (ADR-073 §4.5, ADR-069 §7.1, ADR-092 §2.2).

A saga declares ``trigger_event``: the event that starts it. The
trigger system turns that declaration into the ``saga.<name>.started``
event the fold projection and ``SagaSystem`` already consume, with an
id derived from the trigger so a re-fold cannot start a second
instance, and with ``definition_version`` pinned at the start.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaProjection,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.concordos.saga._trigger import SagaTriggerSystem
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

FIXED_NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The domain component the fixture FSM would drive."""

    status: str = "draft"


def _config(trigger_event: str | None = "order.approved") -> SagaConfig:
    """A one-step saga with the given declared trigger."""
    return SagaConfig(
        name="OrderFulfilment",
        trigger_event=trigger_event,
        steps=(SagaStepConfig(name="charge", tool_name="charge_payment"),),
    )


def _view(
    trigger_type: str = "order.approved",
    *,
    data: dict[str, object] | None = None,
    progress: SagaProgressComponent | None = None,
):
    """An agent view whose latest domain event is ``trigger_type``."""
    builder = AgentViewBuilder("order-1").with_trigger(
        trigger_type, data=data or {"state": "approved"}
    )
    if progress is not None:
        builder = builder.with_component(progress)
    return builder.build()


def _run(system, view):
    """Run ``system`` against a one-agent world built from ``view``."""
    return run_system(
        system,
        WorldBuilder().with_agent(view).build(),
        correlation=CorrelationContext(correlation_id=uuid4()),
    )


def test_trigger_event_starts_the_saga() -> None:
    """The declared trigger yields one ``saga.<name>.started`` event."""
    view = _view()

    events = _run(SagaTriggerSystem(_config()), view)

    assert [event.event_type for event in events] == ["saga.OrderFulfilment.started"]
    started = events[0]
    assert started.data["saga_id"] == str(view.last_event_id)
    assert started.data["definition_version"] == "1.0"
    assert started.data["state"] == "approved"
    assert started.causation_id is not None


def test_started_event_id_is_derived_from_the_trigger() -> None:
    """The same trigger yields the same event id; a different one does not."""
    system = SagaTriggerSystem(_config())
    view = _view()

    first = _run(system, view)[0]
    second = _run(system, view)[0]
    other = _run(system, _view(data={"state": "other"}))[0]

    assert first.event_id == second.event_id
    assert first.event_id != other.event_id


def test_other_events_do_not_start_the_saga() -> None:
    """An event that is not the declared trigger starts nothing."""
    events = _run(SagaTriggerSystem(_config()), _view("order.cancelled"))

    assert events == []


def test_cursor_gate_skips_an_already_seen_trigger() -> None:
    """A view whose cursor already points at the trigger emits nothing."""
    view = _view()
    seen = replace(view, cursors={"SagaTriggerSystem": str(view.last_event_id)})

    assert _run(SagaTriggerSystem(_config()), seen) == []


def test_in_flight_instance_blocks_a_second_start() -> None:
    """A second trigger while an instance is in flight starts nothing."""
    progress = SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step="charge",
        direction="forward",
        step_order=("charge",),
        step_states={"charge": "in_flight"},
        step_results={},
        compensate_stack=(),
        started_at=FIXED_NOW,
    )

    events = _run(SagaTriggerSystem(_config()), _view(progress=progress))

    assert events == []


def test_concordo_installs_the_trigger_system_only_when_declared() -> None:
    """``WorkflowSagaConcordo`` carries the trigger system iff declared."""
    with_trigger = WorkflowSagaConcordo(config=_config())
    without = WorkflowSagaConcordo(config=_config(trigger_event=None))

    assert "SagaTriggerSystem" in [type(s).__name__ for s in with_trigger.systems]
    assert "SagaTriggerSystem" not in [type(s).__name__ for s in without.systems]


def test_blank_trigger_event_is_rejected() -> None:
    """A blank ``trigger_event`` is a typo, not a declaration."""
    with pytest.raises(ValueError, match="trigger_event"):
        _config(trigger_event="   ")


def test_started_event_dispatches_the_first_step() -> None:
    """Trigger -> projection -> saga system dispatches the first step."""
    config = _config()
    started = _run(SagaTriggerSystem(config), _view())[0]

    # The dispatcher's base fold makes the ``started`` event the agent's
    # latest domain event; the saga projection then materialises the
    # progress component from it.
    next_view = (
        AgentViewBuilder("order-1")
        .with_trigger("saga.OrderFulfilment.started", data=dict(started.data))
        .with_last_event_id(str(started.event_id))
        .build()
    )
    world = SagaProjection(config)(
        WorldBuilder().with_agent(next_view).build(),
        [started],
    )
    projected = world.get_agent("order-1")
    progress = projected.get_component(SagaProgressComponent)
    assert progress is not None
    assert progress.definition_version == "1.0"

    events = run_system(
        WorkflowSagaConcordo(config=config).systems[0],
        world,
        correlation=CorrelationContext(correlation_id=uuid4()),
    )

    assert "tool.charge_payment.requested" in [event.event_type for event in events]


def test_a_new_instance_resets_the_previous_history() -> None:
    """``started`` after a finished instance starts from a clean history."""
    config = _config()
    finished = SagaProgressComponent(
        saga_id="saga-1",
        saga_name="OrderFulfilment",
        current_step="charge",
        direction="done",
        step_order=("charge",),
        step_states={"charge": "completed"},
        step_results={"charge": {"ok": True}},
        compensate_stack=(),
        started_at=FIXED_NOW,
    )
    world = WorldBuilder().with_agent(_view(progress=finished)).build()
    started = Event.create(
        event_type="saga.OrderFulfilment.started",
        agent_id="order-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={"saga_id": "saga-2"},
    )

    projected = SagaProjection(config)(world, [started])
    progress = projected.get_agent("order-1").get_component(SagaProgressComponent)

    assert progress is not None
    assert progress.saga_id == "saga-2"
    assert progress.direction == "forward"
    assert progress.step_states == {}
    assert progress.step_results == {}
    assert progress.current_step == ""

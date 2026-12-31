# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 5d: consumption must be auditable, not only declared.

The static contract (items 5b and 5c) proves that a declared port
has a consumer. The audit proves the stronger property: when the
port's event actually arrives, the derived systems react. The
evidence already exists in the causation chain -- the FSM stamps
``causation_id`` with the trigger's event id, and a saga's
``started`` event carries the trigger's id and payload.

``AgentContractVerifier.verify_consumption`` is the test-tier
audit: for every declared port, in some state the agent declares,
the derived systems must emit at least one event in reaction to
that port as the trigger. A refusal counts as a reaction; silence
does not.

``test_the_derived_systems_react_to_a_declared_port`` is a guard:
it pins the audit's semantics with the real systems and is green
today. The other test is red because the audit does not exist yet.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, AgentInterface, RoleSpec
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent
from kntgraph.testing import (
    AgentContractVerifier,
    AgentViewBuilder,
    ContractViolation,
    WorldBuilder,
    run_system,
)

FACT = "erp.invoice_paid"


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the FSM reads its state from."""

    status: str = "draft"
    amount: float = 0.0


def _fsm() -> FSMConfig:
    """A one-transition FSM whose initial state is the component default."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {FACT: FSMTransition(to="validating")}},
        terminal=frozenset({"validating"}),
    )


def _definition(*, with_fsm: bool) -> AgentDefinition:
    return AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout"),
        interface=AgentInterface(inbound_events=(FACT,)),
        fsm=_fsm() if with_fsm else None,
    )


def test_the_derived_systems_react_to_a_declared_port() -> None:
    """Guard: a declared port with a transition produces a caused reaction."""
    definition = _definition(with_fsm=True)
    runtime = definition.runtime(agent_id="agent-1")

    view = (
        AgentViewBuilder("agent-1")
        .with_component(OrderComponent(status="draft", amount=10.0))
        .with_trigger(FACT)
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    emitted: list[Event] = []
    for system in runtime.systems:
        emitted.extend(run_system(system, world, correlation=CorrelationContext.new()))

    assert emitted, "no system reacted to a port the definition declares"
    assert any(
        str(event.causation_id) == str(view.last_event_id) for event in emitted
    ), "the reaction does not reference the triggering event, so it is not evidence"


def test_verify_consumption_rejects_a_port_nothing_reacts_to() -> None:
    """The audit must fail a declared port no derived system reacts to."""
    definition = _definition(with_fsm=False)

    with pytest.raises(ContractViolation, match=FACT):
        AgentContractVerifier.verify_consumption(definition)

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for items 5b and 5c: the port contract must be bidirectional.

An **intent** is a request: it arrives from a driving adapter, and
the agent may refuse it. An **event** is a fact: it already
happened, and the agent reacts. Today ``verify_local_interface``
only checks that every visible consumer is declared; a declared
port nothing consumes passes validation, and a request port that
cannot be refused passes too.

The rules pinned here:

- every declared port has a consumer -- an FSM transition, a saga
  ``trigger_event``, or a system that declares what it consumes
  (``consumed_events``, or the existing role-system
  ``REQUEST_EVENT_TYPE``);
- a request port needs a consumer that can refuse: a guarded FSM
  transition, or a declaring system. A saga trigger alone cannot
  refuse -- ``SagaTriggerSystem`` has no guard and no rejection
  path;
- a type cannot be both a request and a fact in the same agent.

The tests named ``*_counts_as_*`` and ``*_is_accepted*`` are
guards: green today, and they must stay green after the fix.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, AgentInterface, RoleSpec
from kntgraph.concordos import Specification, StepContext
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core.event import Event
from kntgraph.core.world import DomainComponent, World
from kntgraph.testing import AgentContractVerifier, ContractViolation

FACT = "erp.invoice_paid"
REQUEST = "user.intent"


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the FSM reads its state from."""

    status: str = "draft"
    amount: float = 0.0


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """A guard, so the transition it guards can refuse a request."""

    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and order.amount <= self.max_amount


class _ConsumerSystem:
    """A custom system that declares the event types it consumes."""

    consumed_events: tuple[str, ...] = (FACT,)

    def __call__(self, world: World) -> list[Event]:
        return []


class _RoleStyleSystem:
    """A system using the existing role-system declaration convention."""

    REQUEST_EVENT_TYPE = FACT

    def __call__(self, world: World) -> list[Event]:
        return []


class _OpaqueSystem:
    """A custom system that declares nothing about what it consumes."""

    def __call__(self, world: World) -> list[Event]:
        return []


def _fsm(event_type: str, *, guard: Specification | None = None) -> FSMConfig:
    """A one-transition FSM whose initial state is the component default."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={
            "draft": {event_type: FSMTransition(to="validating", guard=guard)}
        },
        terminal=frozenset({"validating"}),
    )


def _saga(trigger_event: str) -> SagaConfig:
    return SagaConfig(
        name="Fulfilment",
        steps=(SagaStepConfig(name="reserve", tool_name="reserve_inventory"),),
        trigger_event=trigger_event,
    )


def _definition(
    *,
    interface: AgentInterface,
    fsm: FSMConfig | None = None,
    sagas: tuple[SagaConfig, ...] = (),
    extra_systems: tuple[object, ...] = (),
) -> AgentDefinition:
    return AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout", allowed_tools=("reserve_inventory",)),
        interface=interface,
        fsm=fsm,
        sagas=sagas,
        extra_systems=extra_systems,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# 5b -- every declared port has a consumer
# ---------------------------------------------------------------------------


def test_a_declared_event_port_without_a_consumer_is_rejected() -> None:
    """A fact port nothing reacts to is a dead declaration, not a port."""
    definition = _definition(interface=AgentInterface(inbound_events=(FACT,)))

    with pytest.raises(ContractViolation, match=FACT):
        AgentContractVerifier.verify_definition(definition)


def test_a_custom_system_declaring_consumed_events_counts_as_a_consumer() -> None:
    """Guard: a system that declares what it consumes satisfies the port."""
    definition = _definition(
        interface=AgentInterface(inbound_events=(FACT,)),
        extra_systems=(_ConsumerSystem(),),
    )

    AgentContractVerifier.verify_definition(definition)


def test_a_custom_system_without_a_declaration_does_not_count_as_a_consumer() -> None:
    """The verifier cannot see inside an opaque system, so it cannot count it."""
    definition = _definition(
        interface=AgentInterface(inbound_events=(FACT,)),
        extra_systems=(_OpaqueSystem(),),
    )

    with pytest.raises(ContractViolation, match=FACT):
        AgentContractVerifier.verify_definition(definition)


def test_a_role_system_request_event_type_counts_as_a_consumer() -> None:
    """Guard: the existing role-system convention is a declaration too."""
    definition = _definition(
        interface=AgentInterface(inbound_events=(FACT,)),
        extra_systems=(_RoleStyleSystem(),),
    )

    AgentContractVerifier.verify_definition(definition)


# ---------------------------------------------------------------------------
# 5c -- a request port needs a refusal path
# ---------------------------------------------------------------------------


def test_a_request_port_without_a_consumer_is_rejected() -> None:
    """A request the agent never processes is a dead declaration."""
    definition = _definition(interface=AgentInterface(inbound_intents=(REQUEST,)))

    with pytest.raises(ContractViolation, match=REQUEST):
        AgentContractVerifier.verify_definition(definition)


def test_a_request_port_consumed_only_by_a_saga_trigger_is_rejected() -> None:
    """A saga trigger has no guard and no rejection: it cannot refuse."""
    definition = _definition(
        interface=AgentInterface(inbound_intents=(REQUEST,)),
        sagas=(_saga(REQUEST),),
    )

    with pytest.raises(ContractViolation, match=REQUEST):
        AgentContractVerifier.verify_definition(definition)


def test_a_request_port_consumed_by_a_guarded_transition_is_accepted() -> None:
    """Guard: a guard is the acceptance decision -- the request can be refused."""
    definition = _definition(
        interface=AgentInterface(inbound_intents=(REQUEST,)),
        fsm=_fsm(REQUEST, guard=AmountWithinLimit(max_amount=100.0)),
    )

    AgentContractVerifier.verify_definition(definition)


def test_a_request_port_consumed_by_an_unguarded_transition_is_rejected() -> None:
    """Without a guard the transition always fires: the request cannot be refused."""
    definition = _definition(
        interface=AgentInterface(inbound_intents=(REQUEST,)),
        fsm=_fsm(REQUEST),
    )

    with pytest.raises(ContractViolation, match=REQUEST):
        AgentContractVerifier.verify_definition(definition)


def test_a_fact_port_consumed_by_an_unguarded_transition_is_accepted() -> None:
    """Guard: a fact needs no refusal path -- it already happened."""
    definition = _definition(
        interface=AgentInterface(inbound_events=(FACT,)),
        fsm=_fsm(FACT),
    )

    AgentContractVerifier.verify_definition(definition)


def test_a_type_declared_as_both_request_and_fact_is_rejected() -> None:
    """One type, one kind: a request is not a fact for the same agent."""
    definition = _definition(
        interface=AgentInterface(
            inbound_intents=("order.submitted",),
            inbound_events=("order.submitted",),
        ),
        fsm=_fsm("order.submitted", guard=AmountWithinLimit(max_amount=100.0)),
    )

    with pytest.raises(ContractViolation, match="order.submitted"):
        AgentContractVerifier.verify_definition(definition)

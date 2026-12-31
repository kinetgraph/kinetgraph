# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ADR-090: AgentInterface and fleet topology verification."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass

import pytest

from kntgraph.agents import AgentDefinition, AgentInterface, ToolPolicy
from kntgraph.concordos import ProfileTierIs, Specification
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier, AgentContractViolation


@dataclass(frozen=True, slots=True)
class _OrderState(DomainComponent):
    status: str = "draft"


def _agent(
    name: str,
    *,
    interface: AgentInterface | None = None,
) -> AgentDefinition:
    if interface is None:
        return AgentDefinition(name=name, policy=ToolPolicy())
    return AgentDefinition(
        name=name,
        policy=ToolPolicy(),
        interface=interface,
    )


# ---------------------------------------------------------------------------
# AgentInterface validation
# ---------------------------------------------------------------------------


def test_agent_interface_is_frozen_and_validates_entries() -> None:
    """AgentInterface is frozen and rejects blank, duplicate, or invalid entries."""
    iface = AgentInterface(
        inbound_intents=("order.submitted",),
        inbound_events=("credit.approved",),
        outbound_events=("invoice.issued", "invoice.failed"),
        terminal_events=("invoice.issued",),
    )
    assert iface.inbound_intents == ("order.submitted",)
    with pytest.raises(FrozenInstanceError):
        iface.inbound_intents = ()  # type: ignore[misc]

    with pytest.raises(ValueError, match="inbound_intents"):
        AgentInterface(inbound_intents=("",))
    with pytest.raises(ValueError, match="duplicate"):
        AgentInterface(outbound_events=("a", "a"))
    with pytest.raises(ValueError, match="terminal_events"):
        AgentInterface(
            outbound_events=("invoice.issued",),
            terminal_events=("invoice.unknown",),
        )


def test_agent_definition_defaults_to_empty_interface() -> None:
    """AgentDefinition defaults interface to an empty AgentInterface."""
    definition = _agent("checkout")
    assert definition.interface == AgentInterface()


# ---------------------------------------------------------------------------
# Fleet choreography topology verification
# ---------------------------------------------------------------------------


def test_verify_fleet_accepts_coherent_bounded_context_choreography() -> None:
    """A coherent multi-context event choreography passes verification."""
    antifraud = _agent(
        "antifraud",
        interface=AgentInterface(
            inbound_intents=("order.submitted",),
            outbound_events=("credit.approved", "credit.rejected"),
            terminal_events=("credit.rejected",),
        ),
    )
    billing = _agent(
        "billing",
        interface=AgentInterface(
            inbound_events=("credit.approved",),
            outbound_events=("invoice.issued",),
            terminal_events=("invoice.issued",),
        ),
    )

    AgentContractVerifier.verify_fleet((antifraud, billing))


def test_verify_fleet_allows_inbound_intents_without_producer_agent() -> None:
    """Inbound intents come from external adapters and need no producer agent."""
    intake = _agent(
        "intake",
        interface=AgentInterface(
            inbound_intents=("webhook.payment_received",),
            outbound_events=("payment.recorded",),
            terminal_events=("payment.recorded",),
        ),
    )

    AgentContractVerifier.verify_fleet((intake,))


def test_verify_fleet_rejects_missing_producer_for_inbound_event() -> None:
    """An inbound_event with no producing agent fails fleet verification."""
    billing = _agent(
        "billing",
        interface=AgentInterface(
            inbound_events=("credit.approved",),
            outbound_events=("invoice.issued",),
            terminal_events=("invoice.issued",),
        ),
    )

    with pytest.raises(AgentContractViolation, match="credit.approved"):
        AgentContractVerifier.verify_fleet((billing,))


def test_verify_fleet_rejects_unconsumed_non_terminal_outbound_event() -> None:
    """A non-terminal outbound_event with no consumer fails fleet verification."""
    billing = _agent(
        "billing",
        interface=AgentInterface(
            inbound_intents=("invoice.requested",),
            outbound_events=("invoice.issued", "invoice.failed"),
            terminal_events=("invoice.issued",),
        ),
    )

    with pytest.raises(AgentContractViolation, match="invoice.failed"):
        AgentContractVerifier.verify_fleet((billing,))


def test_verify_fleet_rejects_non_terminal_event_cycle() -> None:
    """A cycle of agents with no terminal exit fails fleet verification."""
    agent_a = _agent(
        "agent_a",
        interface=AgentInterface(
            inbound_events=("b.ping",),
            outbound_events=("a.ping",),
        ),
    )
    agent_b = _agent(
        "agent_b",
        interface=AgentInterface(
            inbound_events=("a.ping",),
            outbound_events=("b.ping",),
        ),
    )

    with pytest.raises(AgentContractViolation, match="cycle"):
        AgentContractVerifier.verify_fleet((agent_a, agent_b))


def test_verify_fleet_allows_cycle_with_terminal_exit() -> None:
    """A cycle where at least one participating agent has a terminal exit passes."""
    agent_a = _agent(
        "agent_a",
        interface=AgentInterface(
            inbound_intents=("start",),
            inbound_events=("b.retry",),
            outbound_events=("a.try",),
        ),
    )
    agent_b = _agent(
        "agent_b",
        interface=AgentInterface(
            inbound_events=("a.try",),
            outbound_events=("b.retry", "b.done"),
            terminal_events=("b.done",),
        ),
    )

    AgentContractVerifier.verify_fleet((agent_a, agent_b))


def test_render_fleet_mermaid_produces_valid_flowchart() -> None:
    """render_fleet_mermaid renders intents, inter-agent edges, and terminals."""
    antifraud = _agent(
        "antifraud",
        interface=AgentInterface(
            inbound_intents=("order.submitted",),
            outbound_events=("credit.approved",),
        ),
    )
    billing = _agent(
        "billing",
        interface=AgentInterface(
            inbound_events=("credit.approved",),
            outbound_events=("invoice.issued",),
            terminal_events=("invoice.issued",),
        ),
    )

    diagram = AgentContractVerifier.render_fleet_mermaid((antifraud, billing))
    assert diagram.startswith("flowchart LR")
    assert "order.submitted" in diagram
    assert "credit.approved" in diagram
    assert "invoice.issued" in diagram
    assert "antifraud" in diagram
    assert "billing" in diagram


# ---------------------------------------------------------------------------
# Local consistency: AgentInterface x FSM / Saga trigger_event (ADR-090 §2.2)
# ---------------------------------------------------------------------------


def _local_fsm(
    *,
    on_entry: dict[str, str] | None = None,
    submitted_guard: Specification | None = None,
) -> FSMConfig:
    return FSMConfig(
        component_type=_OrderState,
        state_field="status",
        transitions={
            "draft": {
                "order.submitted": FSMTransition(to="approved", guard=submitted_guard)
            },
            "approved": {"order.cancelled": FSMTransition(to="cancelled")},
        },
        on_entry=on_entry or {},
        terminal=frozenset({"cancelled"}),
    )


def _local_saga(*, trigger_event: str | None = None) -> SagaConfig:
    return SagaConfig(
        name="Fulfilment",
        trigger_event=trigger_event,
        steps=(SagaStepConfig(name="reserve", tool_name="reserve_inventory"),),
    )


def test_verify_definition_accepts_coherent_local_interface() -> None:
    """FSM transitions, internal on_entry -> trigger_event, and outbound align."""
    definition = AgentDefinition(
        name="checkout",
        policy=ToolPolicy(allowed_tools=("reserve_inventory",)),
        fsm=_local_fsm(
            on_entry={"approved": "order.approval_confirmed"},
            submitted_guard=ProfileTierIs(tier="vip"),
        ),
        sagas=(_local_saga(trigger_event="order.approval_confirmed"),),
        domain_types=(_OrderState,),
        interface=AgentInterface(
            inbound_intents=("order.submitted",),
            inbound_events=("order.cancelled",),
            outbound_events=("order.approval_confirmed",),
        ),
    )

    AgentContractVerifier.verify_definition(definition, initial_state="draft")


def test_verify_definition_rejects_undeclared_fsm_transition_event() -> None:
    """When interface is populated, undeclared FSM transition events fail."""
    definition = AgentDefinition(
        name="checkout",
        policy=ToolPolicy(),
        fsm=_local_fsm(),
        domain_types=(_OrderState,),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="order.cancelled"):
        AgentContractVerifier.verify_definition(definition, initial_state="draft")


def test_verify_definition_rejects_undeclared_saga_trigger_event() -> None:
    """When interface is populated, an undeclared saga trigger_event fails."""
    definition = AgentDefinition(
        name="checkout",
        policy=ToolPolicy(allowed_tools=("reserve_inventory",)),
        sagas=(_local_saga(trigger_event="credit.approved"),),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="credit.approved"):
        AgentContractVerifier.verify_definition(definition)


def test_verify_definition_rejects_undeclared_fsm_on_entry_outbound_event() -> None:
    """Non-tool FSM on_entry events not consumed locally must be in outbound_events."""
    definition = AgentDefinition(
        name="checkout",
        policy=ToolPolicy(),
        fsm=_local_fsm(on_entry={"approved": "order.approval_confirmed"}),
        domain_types=(_OrderState,),
        interface=AgentInterface(
            inbound_intents=("order.submitted", "order.cancelled"),
        ),
    )

    with pytest.raises(AgentContractViolation, match="order.approval_confirmed"):
        AgentContractVerifier.verify_definition(definition, initial_state="draft")

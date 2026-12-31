# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red tests: a declared domain surface is enforced at derivation (ADR-088 §3.3).

``AgentDefinition.domain_types`` declares which ``DomainComponent``
subclasses the agent's Specifications read. Only the loader and the
verifier read it: ``derive_runtime`` ignores the field, so an agent can
declare a surface that excludes the component its own FSM governs and
still install. The guard belongs where the runtime is derived, because
``runtime()``, ``install()`` and the catalog path all go through it.

The tests named ``*_still_*`` are guards: green today, and they must
stay green after the fix.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, ToolPolicy
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.core.world import DomainComponent


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the agent's FSM governs."""

    status: str = "draft"


@dataclass(frozen=True, slots=True)
class InvoiceComponent(DomainComponent):
    """A component the agent declares but does not govern."""

    status: str = "draft"


def _fsm() -> FSMConfig:
    """An FSM over ``OrderComponent``, reachable and dead-end free."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {"order.submitted": FSMTransition(to="approved")}},
        terminal=frozenset({"approved"}),
    )


def _definition(*, domain_types: tuple[type[DomainComponent], ...]) -> AgentDefinition:
    """An agent whose FSM governs ``OrderComponent``."""
    return AgentDefinition(
        name="checkout",
        policy=ToolPolicy(),
        fsm=_fsm(),
        domain_types=domain_types,
    )


def test_runtime_refuses_a_surface_without_the_fsm_component() -> None:
    """A declared surface that excludes the FSM's component cannot be derived."""
    definition = _definition(domain_types=(InvoiceComponent,))

    with pytest.raises(ValueError, match="OrderComponent"):
        definition.runtime(agent_id="checkout-1")


def test_runtime_derives_when_the_surface_includes_the_fsm_component() -> None:
    """A declared surface containing the FSM's component derives normally."""
    runtime = _definition(domain_types=(OrderComponent,)).runtime(agent_id="checkout-1")

    assert runtime.name == "agent:checkout"


def test_runtime_still_derives_without_a_declared_surface() -> None:
    """Guard: an empty ``domain_types`` declares nothing and constrains nothing."""
    runtime = _definition(domain_types=()).runtime(agent_id="checkout-1")

    assert runtime.name == "agent:checkout"


def test_runtime_still_derives_without_an_fsm() -> None:
    """Guard: with no FSM there is no component to reconcile the surface with."""
    definition = AgentDefinition(
        name="checkout",
        policy=ToolPolicy(),
        domain_types=(InvoiceComponent,),
    )

    assert definition.runtime(agent_id="checkout-1").name == "agent:checkout"

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 6: the FSM graph check must not be opt-in.

``AgentContractVerifier.verify_definition`` only verifies the graph
when the caller passes ``initial_state``, and ``knt agent validate``
only passes it behind ``--initial-state``. The schema has no way to
declare an initial state either, so an unreachable state or a dead
end passes validation by default.

The initial state is not a new declaration: it is the default value
of the ``state_field`` on the registered ``DomainComponent``, which
is where the runtime reads it from.

The tests named ``*_accepts_*`` and ``*_overrides_*`` are guards:
green today, and they must stay green after the fix.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier, ContractViolation


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """A component whose state field carries a default -- the initial state."""

    status: str = "draft"


@dataclass(frozen=True, slots=True)
class NoDefaultComponent(DomainComponent):
    """A component whose state field has no default."""

    status: str


def _definition(fsm: FSMConfig) -> AgentDefinition:
    return AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout"),
        fsm=fsm,
    )


def _well_formed_fsm() -> FSMConfig:
    """draft -> validating -> approved -> cancelled (terminal)."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={
            "draft": {"order.submitted": FSMTransition(to="validating")},
            "validating": {"order.approved": FSMTransition(to="approved")},
            "approved": {"order.cancelled": FSMTransition(to="cancelled")},
        },
        terminal=frozenset({"cancelled"}),
    )


def test_verify_definition_detects_an_unreachable_state_without_the_flag() -> None:
    """An orphan state must be caught with no initial_state argument."""
    fsm = FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={
            "draft": {"order.submitted": FSMTransition(to="validating")},
            "validating": {"order.approved": FSMTransition(to="approved")},
            "archived": {"order.archived": FSMTransition(to="archived")},
        },
        terminal=frozenset({"approved"}),
    )

    with pytest.raises(ContractViolation):
        AgentContractVerifier.verify_definition(_definition(fsm))


def test_verify_definition_detects_a_dead_end_without_the_flag() -> None:
    """A state with no outgoing transition and no terminal mark must be caught."""
    fsm = FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={
            "draft": {"order.submitted": FSMTransition(to="validating")},
            "validating": {"order.approved": FSMTransition(to="approved")},
        },
        terminal=frozenset(),
    )

    with pytest.raises(ContractViolation):
        AgentContractVerifier.verify_definition(_definition(fsm))


def test_verify_definition_refuses_a_component_without_a_state_default() -> None:
    """Without a default there is no initial state, so the graph is unverifiable."""
    fsm = FSMConfig(
        component_type=NoDefaultComponent,
        state_field="status",
        transitions={
            "draft": {"order.submitted": FSMTransition(to="approved")},
        },
        terminal=frozenset({"approved"}),
    )

    with pytest.raises(ContractViolation, match="status"):
        AgentContractVerifier.verify_definition(_definition(fsm))


def test_verify_definition_accepts_a_well_formed_graph_without_the_flag() -> None:
    """Guard: a reachable, dead-end-free graph passes with no argument."""
    AgentContractVerifier.verify_definition(_definition(_well_formed_fsm()))


def test_explicit_initial_state_overrides_the_component_default() -> None:
    """Guard: an explicit initial_state still wins over the inferred one."""
    with pytest.raises(ContractViolation):
        AgentContractVerifier.verify_definition(
            _definition(_well_formed_fsm()), initial_state="validating"
        )

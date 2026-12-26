# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the tool references an ``AgentDefinition`` derives.

A definition references tools from two places: saga steps
(``tool_name`` and ``compensate_tool``) and FSM ``on_entry`` targets
of the form ``tool.<name>.requested`` (ADR-071 §3.4).
``referenced_tools()`` covers both, so ``missing_allowed_tools()`` —
and therefore ``AgentContractVerifier.verify_definition`` — sees every
tool the agent can request.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier, AgentContractViolation


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The domain component the fixtures' FSM drives."""

    status: str = "draft"


def _fsm_with_entry_tool() -> FSMConfig:
    """An FSM whose ``on_entry`` requests a tool on entering ``approved``."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {"order.submitted": FSMTransition(to="approved")}},
        on_entry={"approved": "tool.charge.requested"},
        terminal=frozenset({"approved"}),
    )


def _fsm_with_entry_domain_event() -> FSMConfig:
    """An FSM whose ``on_entry`` emits a domain event, not a tool request."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {"order.submitted": FSMTransition(to="approved")}},
        on_entry={"approved": "order.approved"},
        terminal=frozenset({"approved"}),
    )


def test_referenced_tools_includes_fsm_on_entry_tool_target() -> None:
    """An ``on_entry`` tool target is a tool reference, covered by the policy."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout", allowed_tools=("charge",)),
        fsm=_fsm_with_entry_tool(),
    )

    assert definition.referenced_tools() == frozenset({"charge"})
    assert definition.missing_allowed_tools() == frozenset()


def test_missing_allowed_tools_reports_fsm_on_entry_tool_target() -> None:
    """A tool requested on entry but absent from the policy fails verification."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout"),
        fsm=_fsm_with_entry_tool(),
    )

    assert definition.missing_allowed_tools() == frozenset({"charge"})
    with pytest.raises(AgentContractViolation, match="charge"):
        AgentContractVerifier.verify_definition(definition, initial_state="draft")


def test_on_entry_domain_event_is_not_a_tool_reference() -> None:
    """A domain event on entry references no tool."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout"),
        fsm=_fsm_with_entry_domain_event(),
    )

    assert definition.referenced_tools() == frozenset()


def test_referenced_tools_covers_a_concordo_wrapped_fsm() -> None:
    """A ``BusinessFSMConcordo`` contributes its ``on_entry`` targets too."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout"),
        fsm=BusinessFSMConcordo(config=_fsm_with_entry_tool()),
    )

    assert definition.referenced_tools() == frozenset({"charge"})


def test_a_human_step_and_a_step_without_compensation_reference_no_tool() -> None:
    """A human step and a step with no rollback tool add nothing."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout", allowed_tools=("charge",)),
        sagas=(
            SagaConfig(
                name="S",
                steps=(
                    SagaStepConfig(name="approve", tool_name=None),
                    SagaStepConfig(name="charge", tool_name="charge"),
                ),
            ),
        ),
    )

    assert definition.referenced_tools() == frozenset({"charge"})
    assert definition.missing_allowed_tools() == frozenset()

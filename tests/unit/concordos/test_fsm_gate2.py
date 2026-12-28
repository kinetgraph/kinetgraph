# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Gate 2 (``RoleComponent.allowed_tools``) enforcement in BusinessFSMConcordo.

An FSM ``on_entry`` target of the form ``tool.<name>.requested``
requests a tool on the agent's behalf, so the persona policy applies
exactly as it does to a saga step (ADR-060 §3.0): a tool outside
``RoleComponent.allowed_tools`` yields ``tool.<name>.failed`` with
``error="permission_denied"`` and no request.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from kntgraph.concordos.fsm import FSMConfig, FSMSystem, FSMTransition
from kntgraph.core.components.role import RoleComponent
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system

FIXED_NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The domain component the fixture FSM drives."""

    status: str = "draft"


def _config() -> FSMConfig:
    """An FSM that requests ``charge`` on entering ``approved``."""
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={"draft": {"order.submitted": FSMTransition(to="approved")}},
        on_entry={"approved": "tool.charge.requested"},
        terminal=frozenset({"approved"}),
    )


def _flow() -> CorrelationContext:
    """A hermetic flow correlation for the audit trail (ADR-037 §1.1)."""
    return CorrelationContext(correlation_id=uuid4())


def _run(allowed_tools: list[str] | None) -> list[Event]:
    """Run the FSM for one ``order.submitted`` trigger with the given policy."""
    builder = (
        AgentViewBuilder("order-1")
        .with_component(OrderComponent(status="draft"))
        .with_trigger("order.submitted")
    )
    if allowed_tools is not None:
        builder = builder.with_component(
            RoleComponent(
                persona="checkout",
                instructions="",
                allowed_tools=allowed_tools,
            )
        )
    return run_system(
        FSMSystem(_config(), now=lambda: FIXED_NOW),
        WorldBuilder().with_agent(builder.build()).build(),
        correlation=_flow(),
    )


def test_on_entry_tool_outside_the_policy_is_denied() -> None:
    """A tool absent from ``allowed_tools`` yields a denial, not a request."""
    events = _run(allowed_tools=["reserve_inventory"])

    types = [event.event_type for event in events]
    assert "tool.charge.requested" not in types
    denied = next(event for event in events if event.event_type == "tool.charge.failed")
    assert denied.data["error"] == "permission_denied"
    assert denied.data["source"] == "fsm_gate2"
    assert denied.data["tool_name"] == "charge"
    assert denied.data["state"] == "approved"


def test_on_entry_tool_inside_the_policy_is_requested() -> None:
    """A tool admitted by ``allowed_tools`` is requested as before."""
    events = _run(allowed_tools=["charge"])

    assert "tool.charge.requested" in [event.event_type for event in events]


def test_on_entry_tool_without_a_role_component_is_permissive() -> None:
    """No ``RoleComponent`` installed stays permissive (``has_tool_access``)."""
    events = _run(allowed_tools=None)

    assert "tool.charge.requested" in [event.event_type for event in events]

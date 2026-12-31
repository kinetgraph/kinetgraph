# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red tests: a definition file's request ports must be refusable (ADR-093).

A request is a solicitation: the agent must be able to say no. A
definition file cannot declare systems, so a guarded FSM transition is
the only refusal path it has -- a saga trigger cannot refuse. The loader
knows the file's shape, so it rejects an unrefusable request port with
the dotted path of the offender instead of leaving it to the verifier's
generic message.

The same module pins two things the file's error surface must say: the
tool-coherence error names the policy field that exists, and a step
carrying `param_map` is refused and the key is named (ADR-091 is
Proposed and `SagaStepConfig` has no such field).

The test named ``*_still_*`` is a guard: green today, and it must stay
green after the fix.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentLoaderError,
    load_agent_dict,
)
from kntgraph.concordos import Specification, StepContext
from kntgraph.core._typing import JsonValue
from kntgraph.core.world import DomainComponent


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the file's FSM governs."""

    status: str = "draft"


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """The guard a request port's transition carries."""

    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None


def _registry() -> AgentCapabilityRegistry:
    """A registry holding the file's symbolic names."""
    return (
        AgentCapabilityRegistry.default()
        .register_component("order", OrderComponent)
        .register_spec("amount_within_limit", AmountWithinLimit)
    )


def _agent_dict(*, guard: bool) -> dict[str, JsonValue]:
    """A minimal agent declaring one request port and one FSM transition."""
    transition: dict[str, JsonValue] = {"to": "validating"}
    if guard:
        transition["guard"] = {
            "spec": "amount_within_limit",
            "args": {"max_amount": 100.0},
        }
    return {
        "name": "order-fulfilment",
        "policy": {"allowed_tools": []},
        "interface": {"inbound_intents": ["order.submitted"]},
        "fsm": {
            "component": "order",
            "state_field": "status",
            "transitions": {"draft": {"order.submitted": transition}},
        },
    }


def test_loader_refuses_a_request_port_without_a_guarded_transition() -> None:
    """An unguarded transition cannot refuse, so the file must not load."""
    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(_agent_dict(guard=False), registry=_registry())

    assert excinfo.value.path == "interface.inbound_intents[0]"
    assert "guard" in str(excinfo.value)


def test_loader_refuses_a_request_port_with_no_fsm() -> None:
    """With no FSM the file has no refusal path at all."""
    payload = _agent_dict(guard=True)
    del payload["fsm"]

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    assert excinfo.value.path == "interface.inbound_intents[0]"


def test_loader_accepts_a_request_port_with_a_guarded_transition() -> None:
    """A guarded transition is the refusal path a file may declare."""
    definition = load_agent_dict(_agent_dict(guard=True), registry=_registry())

    assert definition.interface.inbound_intents == ("order.submitted",)


def test_loader_still_accepts_a_fact_port_without_a_guard() -> None:
    """Guard: a fact port needs a consumer, not a refusal path."""
    payload = _agent_dict(guard=False)
    interface = payload["interface"]
    assert isinstance(interface, dict)
    interface["inbound_events"] = ["order.submitted"]
    del interface["inbound_intents"]

    definition = load_agent_dict(payload, registry=_registry())

    assert definition.interface.inbound_events == ("order.submitted",)


def test_tool_coherence_error_names_the_policy_field() -> None:
    """The error must name ``policy.allowed_tools``; ``persona`` is gone."""
    payload = _agent_dict(guard=True)
    payload["sagas"] = [
        {"name": "Reserve", "steps": [{"name": "reserve", "tool": "reserve"}]}
    ]

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    message = str(excinfo.value)
    assert "policy.allowed_tools" in message
    assert "persona" not in message


def test_param_map_is_refused_and_named() -> None:
    """A step carrying ``param_map`` is refused, and the key is named."""
    payload = _agent_dict(guard=True)
    payload["sagas"] = [
        {
            "name": "Reserve",
            "steps": [{"name": "reserve", "param_map": {"amount": "order.amount"}}],
        }
    ]

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    assert "param_map" in str(excinfo.value)

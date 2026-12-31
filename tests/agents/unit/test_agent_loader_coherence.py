# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 2: the loader must enforce what ADR-093 §2.2 promises.

ADR-093 §2.2 states that "tools missing from ``allowed_tools`` fail
fast at load time with a dotted error path". Today
``load_agent_dict`` compiles such a definition without complaint --
only ``AgentContractVerifier.verify_definition`` notices, and only
when the caller remembers to run it. Spec arguments reach
``spec_cls(**kwargs)`` unvalidated, so a mistyped YAML value
explodes during evaluation instead of at load time. Parse errors
escape as third-party exceptions.

The tests named ``*_accepts_*`` and ``*_still_*`` are guards: green
today, and they must stay green after the fix.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentLoaderError,
    load_agent_dict,
    load_agent_json,
    load_agent_yaml,
)
from kntgraph.concordos import Specification, StepContext
from kntgraph.core._typing import JsonValue
from kntgraph.core.world import DomainComponent


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """Domain component registered by the vertical."""

    status: str = "draft"
    amount: float = 0.0


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """Vertical specification with typed float parameters."""

    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and self.min_amount <= order.amount <= self.max_amount


def _registry() -> AgentCapabilityRegistry:
    return (
        AgentCapabilityRegistry.default()
        .register_component("order", OrderComponent)
        .register_spec("amount_within_limit", AmountWithinLimit)
    )


def _payload(
    *,
    allowed_tools: list[str],
    saga_steps: list[dict[str, JsonValue]],
    fsm: dict[str, JsonValue] | None = None,
) -> dict[str, JsonValue]:
    """A minimal agent definition with one saga and an optional FSM."""
    payload: dict[str, JsonValue] = {
        "name": "order-fulfilment",
        "persona": {"name": "fulfilment", "allowed_tools": allowed_tools},
        "sagas": [{"name": "OrderFulfilment", "steps": saga_steps}],
    }
    if fsm is not None:
        payload["fsm"] = fsm
    return payload


def test_loader_rejects_a_saga_tool_outside_allowed_tools() -> None:
    """A forward step the role does not allow must fail at load time."""
    payload = _payload(
        allowed_tools=["reserve_inventory"],
        saga_steps=[{"name": "charge", "tool": "charge_payment"}],
    )

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    message = str(excinfo.value)
    assert "charge_payment" in message
    assert "sagas[0].steps[0]" in message, "ADR-093 §2.2 promises a dotted error path"


def test_loader_rejects_a_compensation_tool_outside_allowed_tools() -> None:
    """A rollback tool the role does not allow must fail at load time."""
    payload = _payload(
        allowed_tools=["charge_payment"],
        saga_steps=[
            {
                "name": "charge",
                "tool": "charge_payment",
                "compensate_tool": "refund_payment",
            }
        ],
    )

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    message = str(excinfo.value)
    assert "refund_payment" in message
    assert "sagas[0].steps[0]" in message


def test_loader_rejects_an_fsm_on_entry_tool_outside_allowed_tools() -> None:
    """An FSM ``on_entry`` tool request is a referenced tool too."""
    payload = _payload(
        allowed_tools=["reserve_inventory"],
        saga_steps=[{"name": "reserve", "tool": "reserve_inventory"}],
        fsm={
            "component": "order",
            "state_field": "status",
            "transitions": {"draft": {"order.submitted": {"to": "approved"}}},
            "on_entry": {"approved": "tool.refund_payment.requested"},
        },
    )

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    message = str(excinfo.value)
    assert "refund_payment" in message
    assert "fsm.on_entry" in message


def test_loader_rejects_spec_arguments_of_the_wrong_type() -> None:
    """A string where the Specification declares a float must not load."""
    payload = _payload(
        allowed_tools=["reserve_inventory"],
        saga_steps=[
            {
                "name": "reserve",
                "tool": "reserve_inventory",
                "skip_when": {
                    "spec": "amount_within_limit",
                    "args": {"min_amount": "1.0", "max_amount": 10.0},
                },
            }
        ],
    )

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(payload, registry=_registry())

    assert "min_amount" in str(excinfo.value)


def test_loader_accepts_an_int_for_a_float_spec_argument() -> None:
    """Guard: JSON integers are valid float arguments."""
    payload = _payload(
        allowed_tools=["reserve_inventory"],
        saga_steps=[
            {
                "name": "reserve",
                "tool": "reserve_inventory",
                "skip_when": {
                    "spec": "amount_within_limit",
                    "args": {"min_amount": 1, "max_amount": 10},
                },
            }
        ],
    )

    definition = load_agent_dict(payload, registry=_registry())

    skip_when = definition.sagas[0].steps[0].skip_when
    assert isinstance(skip_when, AmountWithinLimit)


def test_loader_wraps_malformed_yaml_in_agent_loader_error(tmp_path: Path) -> None:
    """A YAML parse error must arrive as the loader's typed error."""
    pytest.importorskip("yaml")
    path = tmp_path / "agent.yaml"
    path.write_text(
        "name: x\npersona:\n  name: p\n  allowed_tools: [\n", encoding="utf-8"
    )

    with pytest.raises(AgentLoaderError):
        load_agent_yaml(path, registry=_registry())


def test_loader_wraps_malformed_json_in_agent_loader_error(tmp_path: Path) -> None:
    """A JSON parse error must arrive as the loader's typed error."""
    path = tmp_path / "agent.json"
    path.write_text(json.dumps({"name": "x"})[:-1], encoding="utf-8")

    with pytest.raises(AgentLoaderError):
        load_agent_json(path, registry=_registry())


def test_loader_still_raises_file_not_found_for_a_missing_path(
    tmp_path: Path,
) -> None:
    """Guard: a missing file stays an environment error, not a content error."""
    with pytest.raises(FileNotFoundError):
        load_agent_json(tmp_path / "missing.json", registry=_registry())


def test_loader_wraps_a_definition_validation_error() -> None:
    """A blank name passes the schema and fails the definition's own rule."""
    payload = {"name": "  ", "persona": {"name": "p"}}

    with pytest.raises(AgentLoaderError, match="name"):
        load_agent_dict(payload, registry=_registry())

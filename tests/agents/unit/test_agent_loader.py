# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ADR-093: declarative agent loader and capability registry."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentDefinition,
    AgentInterface,
    AgentLoaderError,
    RoleProjection,
    load_agent_dict,
    load_agent_json,
    load_agent_yaml,
)
from kntgraph.concordos import Specification, StepContext, build_step_context
from kntgraph.concordos.fsm import FSMConfig
from kntgraph.concordos.saga import SagaConfig
from kntgraph.core._typing import JsonValue
from kntgraph.core.components.memory import ProfileComponent
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier, AgentViewBuilder, WorldBuilder

FIXED_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """Domain component registered by the vertical."""

    status: str = "draft"
    amount: float = 0.0


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """Custom vertical specification with typed parameters."""

    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and self.min_amount <= order.amount <= self.max_amount


@dataclass(frozen=True, slots=True)
class OrderIsFree(Specification):
    """Custom zero-arg vertical specification."""

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and order.amount == 0.0


class _CustomRoleProjection(RoleProjection):
    """Custom role projection subclass registered by name."""


def _registry() -> AgentCapabilityRegistry:
    return (
        AgentCapabilityRegistry.default()
        .register_component("order", OrderComponent)
        .register_spec("amount_within_limit", AmountWithinLimit)
        .register_spec("order_is_free", OrderIsFree)
        .register_role_projection("custom_role", _CustomRoleProjection)
    )


def _full_agent_dict() -> dict[str, JsonValue]:
    return {
        "name": "order-fulfilment",
        "policy": {
            "allowed_tools": [
                "reserve_inventory",
                "release_inventory",
                "charge_payment",
                "refund_payment",
            ],
        },
        "interface": {
            "inbound_intents": ["order.submitted", "order.cancelled"],
            "inbound_events": ["order.approved"],
            "outbound_events": ["order.approval_confirmed", "order.fulfilled"],
            "terminal_events": ["order.fulfilled"],
        },
        "domain_types": ["order"],
        "fsm": {
            "component": "order",
            "state_field": "status",
            "version": "1.2",
            "terminal": ["cancelled"],
            "on_entry": {"approved": "order.approval_confirmed"},
            "transitions": {
                "draft": {
                    "order.submitted": {
                        "to": "validating",
                        "guard": {
                            "spec": "amount_within_limit",
                            "args": {"min_amount": 1.0, "max_amount": 100000.0},
                        },
                    }
                },
                "validating": {
                    "order.approved": {
                        "to": "approved",
                        "guard": {
                            "spec": "amount_within_limit",
                            "args": {"min_amount": 1.0, "max_amount": 100000.0},
                        },
                    }
                },
                "approved": {
                    "order.cancelled": {
                        "to": "cancelled",
                        "guard": {
                            "spec": "amount_within_limit",
                            "args": {"min_amount": 1.0, "max_amount": 100000.0},
                        },
                    }
                },
            },
        },
        "sagas": [
            {
                "name": "OrderFulfilment",
                "version": "1.2",
                "steps": [
                    {
                        "name": "reserve",
                        "tool": "reserve_inventory",
                        "compensate_tool": "release_inventory",
                        "skip_when": {
                            "any_of": [
                                {"spec": "profile_tier_is", "args": {"tier": "vip"}},
                                {"spec": "order_is_free"},
                            ]
                        },
                    },
                    {
                        "name": "charge",
                        "tool": "charge_payment",
                        "compensate_tool": "refund_payment",
                        "skip_when": {
                            "not": {
                                "spec": "amount_within_limit",
                                "args": {"min_amount": 1.0, "max_amount": 100000.0},
                            }
                        },
                    },
                ],
            }
        ],
    }


def test_registry_default_has_builtin_specs_and_rejects_duplicates() -> None:
    """Default registry exposes built-in specs and rejects duplicate entries."""
    reg = AgentCapabilityRegistry.default()
    spec = reg.resolve_spec("profile_tier_is", {"tier": "vip"})
    assert spec is not None

    with pytest.raises(ValueError, match="duplicate"):
        reg.register_spec("profile_tier_is", OrderIsFree)
    with pytest.raises(ValueError, match="DomainComponent"):
        reg.register_component("base", DomainComponent)


def test_load_agent_dict_builds_verified_definition_with_wired_specs() -> None:
    """load_agent_dict produces a full AgentDefinition that passes contract checks."""
    definition = load_agent_dict(_full_agent_dict(), registry=_registry())

    assert isinstance(definition, AgentDefinition)
    assert definition.name == "order-fulfilment"
    assert definition.interface == AgentInterface(
        inbound_intents=("order.submitted", "order.cancelled"),
        inbound_events=("order.approved",),
        outbound_events=("order.approval_confirmed", "order.fulfilled"),
        terminal_events=("order.fulfilled",),
    )
    assert isinstance(definition.fsm, FSMConfig)
    assert len(definition.sagas) == 1
    assert isinstance(definition.sagas[0], SagaConfig)

    # Full ADR-088/089 contract verification works unchanged on loaded definitions.
    AgentContractVerifier.verify_definition(definition, initial_state="draft")
    AgentContractVerifier.verify_runtime_derivation(definition)
    AgentContractVerifier.verify_role_roundtrip(definition)

    # Verify wired FSM guard and Saga combinator specs actually evaluate.
    guard = definition.fsm.transitions["validating"]["order.approved"].guard
    assert guard is not None
    view_ok = (
        AgentViewBuilder("order-1")
        .with_component(OrderComponent(status="validating", amount=250.0))
        .with_component(ProfileComponent(tenant_id="t1", user_id="u1", tier="vip"))
        .build()
    )
    ctx = build_step_context(
        view_ok, WorldBuilder().with_agent(view_ok).build(), FIXED_NOW
    )
    assert guard.is_satisfied_by(ctx) is True

    skip_reserve = definition.sagas[0].steps[0].skip_when
    assert skip_reserve is not None
    assert skip_reserve.is_satisfied_by(ctx) is True


def test_load_agent_json_and_yaml_from_disk(tmp_path: Path) -> None:
    """JSON and YAML files load into identical AgentDefinition objects."""
    payload = _full_agent_dict()
    json_file = tmp_path / "agent.json"
    json_file.write_text(json.dumps(payload), encoding="utf-8")

    from_json = load_agent_json(json_file, registry=_registry())
    assert from_json.name == "order-fulfilment"

    yaml = pytest.importorskip("yaml")
    yaml_file = tmp_path / "agent.yaml"
    yaml_file.write_text(yaml.safe_dump(payload), encoding="utf-8")
    from_yaml = load_agent_yaml(yaml_file, registry=_registry())
    assert from_yaml == from_json


def test_load_agent_supports_custom_role_projection_from_registry() -> None:
    """role_projection name resolves to the registered RoleProjection subclass."""
    payload = {
        "name": "custom-proj-agent",
        "policy": {"allowed_tools": []},
        "role_projection": "custom_role",
    }

    definition = load_agent_dict(payload, registry=_registry())
    assert definition.role_projection_cls is _CustomRoleProjection


def test_load_agent_rejects_unknown_keys_unregistered_spec_and_bad_args() -> None:
    """Loader fails fast with AgentLoaderError on schema or registry mismatches."""
    with pytest.raises(AgentLoaderError, match="unexpected_field"):
        load_agent_dict(
            {"name": "x", "policy": {"allowed_tools": []}, "unexpected_field": 1},
            registry=_registry(),
        )

    bad_spec = _full_agent_dict()
    bad_spec["sagas"][0]["steps"][0]["skip_when"] = {"spec": "does_not_exist"}  # type: ignore[index]
    with pytest.raises(AgentLoaderError, match="does_not_exist"):
        load_agent_dict(bad_spec, registry=_registry())

    bad_args = _full_agent_dict()
    bad_args["sagas"][0]["steps"][0]["skip_when"] = {  # type: ignore[index]
        "spec": "profile_tier_is",
        "args": {"wrong_arg": 123},
    }
    with pytest.raises(AgentLoaderError, match="profile_tier_is"):
        load_agent_dict(bad_args, registry=_registry())


def test_load_agent_rejects_unknown_component_and_invalid_combinator() -> None:
    """Unregistered components and malformed boolean combinators fail fast."""
    with pytest.raises(AgentLoaderError, match="missing_comp"):
        load_agent_dict(
            {
                "name": "x",
                "policy": {"allowed_tools": []},
                "domain_types": ["missing_comp"],
            },
            registry=_registry(),
        )

    bad_comb = _full_agent_dict()
    bad_comb["sagas"][0]["steps"][0]["skip_when"] = {"all_of": []}  # type: ignore[index]
    with pytest.raises(AgentLoaderError, match="all_of"):
        load_agent_dict(bad_comb, registry=_registry())


def test_load_agent_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    """Loading a non-existent file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_agent_json(tmp_path / "missing.json", registry=_registry())
    with pytest.raises(FileNotFoundError):
        load_agent_yaml(tmp_path / "missing.yaml", registry=_registry())


def test_load_agent_dict_preserves_saga_trigger_event() -> None:
    """SagaConfigSchema accepts trigger_event and wires SagaTriggerSystem."""
    payload = _full_agent_dict()
    sagas = payload["sagas"]
    assert isinstance(sagas, list)
    first_saga = sagas[0]
    assert isinstance(first_saga, dict)
    first_saga["trigger_event"] = "order.approval_confirmed"

    definition = load_agent_dict(payload, registry=_registry())
    assert isinstance(definition.sagas[0], SagaConfig)
    assert definition.sagas[0].trigger_event == "order.approval_confirmed"
    AgentContractVerifier.verify_runtime_derivation(definition)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ({"all_of": ["profile_tier_is"]}, "all_of\\[0\\]"),
        (
            {"spec": "profile_tier_is", "args": {"tier": "vip"}, "extra": 1},
            "unexpected keys",
        ),
        ({"spec": 123}, "must be a string name"),
        ({"spec": "profile_tier_is", "args": []}, "must be a mapping"),
        (
            {
                "all_of": [{"spec": "order_is_free"}],
                "any_of": [{"spec": "order_is_free"}],
            },
            "must have one operator",
        ),
        ({"xor": [{"spec": "order_is_free"}]}, "unknown spec operator"),
        ({"not": "order_is_free"}, "operand must be a mapping"),
    ],
    ids=[
        "item-not-a-mapping",
        "unexpected-key",
        "name-not-a-string",
        "args-not-a-mapping",
        "two-operators",
        "unknown-operator",
        "not-operand-not-a-mapping",
    ],
)
def test_load_agent_rejects_malformed_spec_expressions(
    expression: dict[str, JsonValue],
    expected: str,
) -> None:
    """Every malformed spec expression fails with a dotted path."""
    payload = _full_agent_dict()
    payload["sagas"][0]["steps"][0]["skip_when"] = expression  # type: ignore[index]

    with pytest.raises(AgentLoaderError, match=expected):
        load_agent_dict(payload, registry=_registry())


def test_load_agent_rejects_a_top_level_that_is_not_a_mapping(tmp_path: Path) -> None:
    """A JSON array or a YAML sequence is not an agent definition."""
    json_file = tmp_path / "agent.json"
    json_file.write_text(json.dumps([1, 2]), encoding="utf-8")
    with pytest.raises(AgentLoaderError, match="top-level JSON must be an object"):
        load_agent_json(json_file, registry=_registry())

    yaml = pytest.importorskip("yaml")
    yaml_file = tmp_path / "agent.yaml"
    yaml_file.write_text(yaml.safe_dump(["a", "b"]), encoding="utf-8")
    with pytest.raises(AgentLoaderError, match="top-level YAML must be a mapping"):
        load_agent_yaml(yaml_file, registry=_registry())


def test_registry_refusals() -> None:
    """The registry refuses a blank name, a foreign projection and an unknown one."""
    registry = _registry()

    with pytest.raises(ValueError, match="non-empty string"):
        registry.register_spec("   ", OrderIsFree)
    with pytest.raises(ValueError, match="must subclass RoleProjection"):
        registry.register_role_projection("not_a_projection", object)  # type: ignore[arg-type]
    with pytest.raises(AgentLoaderError, match="unregistered role projection"):
        registry.resolve_role_projection("never_registered")

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for AgentContractVerifier (ADR-088 §5, ADR-089)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core.event import Event
from kntgraph.core.world import DomainComponent, World
from kntgraph.testing import (
    AgentContractVerifier,
    AgentContractViolation,
    FSMContractViolation,
)


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """Domain component for contract verifier tests."""

    status: str = "draft"


@dataclass(frozen=True, slots=True)
class OtherComponent(DomainComponent):
    """Unrelated domain component for mismatch tests."""

    value: str = ""


def _fsm_config(*, include_unreachable: bool = False) -> FSMConfig:
    transitions: dict[str, dict[str, FSMTransition]] = {
        "draft": {"order.submitted": FSMTransition(to="approved")},
        "approved": {"order.cancelled": FSMTransition(to="cancelled")},
    }
    if include_unreachable:
        transitions["orphan"] = {"order.noop": FSMTransition(to="cancelled")}
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions=transitions,
        terminal=frozenset({"cancelled"}),
    )


def _saga_config() -> SagaConfig:
    return SagaConfig(
        name="OrderFulfilment",
        steps=(
            SagaStepConfig(
                name="reserve",
                tool_name="reserve_inventory",
                compensate_tool="release_inventory",
            ),
        ),
    )


def _valid_definition(name: str = "checkout") -> AgentDefinition:
    return AgentDefinition(
        name=name,
        persona=RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory", "release_inventory"),
        ),
        fsm=_fsm_config(),
        sagas=(_saga_config(),),
        domain_types=(OrderComponent,),
    )


def test_verify_definition_accepts_valid_agent() -> None:
    """A coherent agent definition passes all contract checks."""
    AgentContractVerifier.verify_definition(
        _valid_definition(),
        initial_state="draft",
    )


def test_verify_definition_rejects_missing_allowed_tools() -> None:
    """Saga tools missing from RoleSpec.allowed_tools fail verification."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory",),
        ),
        sagas=(_saga_config(),),
    )

    with pytest.raises(AgentContractViolation, match="release_inventory"):
        AgentContractVerifier.verify_definition(definition)


def test_verify_definition_rejects_fsm_component_missing_from_domain_types() -> None:
    """Non-empty domain_types must include the FSM's component_type."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="fulfilment"),
        fsm=_fsm_config(),
        domain_types=(OtherComponent,),
    )

    with pytest.raises(AgentContractViolation, match="OrderComponent"):
        AgentContractVerifier.verify_definition(definition)


def test_verify_definition_delegates_fsm_graph_validation() -> None:
    """Unreachable FSM states are caught via FSMContractVerifier."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="fulfilment"),
        fsm=_fsm_config(include_unreachable=True),
        domain_types=(OrderComponent,),
    )

    with pytest.raises(FSMContractViolation, match="orphan"):
        AgentContractVerifier.verify_definition(definition, initial_state="draft")


def test_verify_runtime_derivation_passes_with_extras() -> None:
    """Runtime derivation check accounts for FSM, sagas, role, and extras."""

    def _extra_system(world: World) -> list[Event]:
        return []

    def _extra_projection(world: World, events: list[Event]) -> World:
        return world

    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory", "release_inventory"),
        ),
        fsm=_fsm_config(),
        sagas=(_saga_config(),),
        extra_systems=(_extra_system,),
        extra_projections=(_extra_projection,),
    )

    AgentContractVerifier.verify_runtime_derivation(definition)


def test_verify_role_roundtrip_passes_for_valid_agent() -> None:
    """RoleProjection round-trips RoleSpec into RoleComponent and Gate 2."""
    AgentContractVerifier.verify_role_roundtrip(_valid_definition())


def test_verify_fleet_accepts_unique_names_and_rejects_duplicates() -> None:
    """Fleet verification catches colliding AgentDefinition names."""
    AgentContractVerifier.verify_fleet(
        (_valid_definition("checkout"), _valid_definition("billing"))
    )

    with pytest.raises(AgentContractViolation, match="checkout"):
        AgentContractVerifier.verify_fleet(
            (_valid_definition("checkout"), _valid_definition("checkout"))
        )

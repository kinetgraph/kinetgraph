# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""kntgraph.testing.agent_harness -- Contract verifier for AgentDefinition.

Verifies the architectural invariants of a declarative agent
(ADR-088 §5, ADR-089 §3.2):

  - Policy coherence: every tool referenced by the agent's sagas
    (forward and compensation) is admitted by ``RoleSpec.allowed_tools``.
  - Domain surface coherence: when ``domain_types`` is declared, the
    FSM's ``component_type`` is included.
  - Sub-concordo contracts: delegates FSM reachability and Saga step
    config checks to ``FSMContractVerifier`` and ``SagaContractVerifier``.
  - Bundle derivation: asserts ``bundle()`` produces the expected
    name, system count, projection count, and ``RoleProjection`` type.
  - Role round-trip: asserts ``RoleProjection`` materialises
    ``RoleComponent`` from the declared ``role_event_type`` and that
    Gate 2 (``has_tool_access``) honours ``RoleSpec.allowed_tools``.
  - Fleet uniqueness: asserts no two ``AgentDefinition`` instances
    collide on ``name`` (and therefore on ``agent:<name>``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kntgraph.concordos.fsm import FSMConfig
from kntgraph.concordos.saga import SagaConfig, WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.testing.concordo_harness import (
    ContractViolation,
    FSMContractVerifier,
    SagaContractVerifier,
)
from kntgraph.testing.world_builder import AgentViewBuilder, WorldBuilder

if TYPE_CHECKING:
    from kntgraph.agents import AgentDefinition

__all__ = [
    "AgentContractVerifier",
    "AgentContractViolation",
]

_DISALLOWED_TOOL_PROBE = "__knt_disallowed_probe__"


class AgentContractViolation(ContractViolation):
    """Raised when an AgentDefinition violates ADR-088 invariants."""


def _fsm_config_of(definition: AgentDefinition) -> FSMConfig | None:
    """Extract the ``FSMConfig`` from a definition, if an FSM is declared."""
    if definition.fsm is None:
        return None
    if isinstance(definition.fsm, FSMConfig):
        return definition.fsm
    return definition.fsm.config


def _saga_config_of(saga: WorkflowSagaConcordo | SagaConfig) -> SagaConfig:
    """Extract the ``SagaConfig`` from a Concordo or raw config."""
    if isinstance(saga, SagaConfig):
        return saga
    return saga.config


@dataclass(frozen=True, slots=True)
class AgentContractVerifier:
    """Verifies ADR-088 declarative agent definitions and derived bundles."""

    @staticmethod
    def verify_definition(
        definition: AgentDefinition,
        *,
        initial_state: str | None = None,
    ) -> None:
        """Verify policy coherence, domain types, and sub-concordo contracts."""
        missing = definition.missing_allowed_tools()
        if missing:
            missing_list = ", ".join(sorted(missing))
            raise AgentContractViolation(
                f"Agent {definition.name!r} references saga tools not in "
                f"RoleSpec.allowed_tools: {missing_list}."
            )

        fsm_cfg = _fsm_config_of(definition)
        if fsm_cfg is not None:
            if (
                definition.domain_types
                and fsm_cfg.component_type not in definition.domain_types
            ):
                raise AgentContractViolation(
                    f"Agent {definition.name!r} declares domain_types without "
                    f"its FSM component_type {fsm_cfg.component_type.__name__!r}."
                )
            if initial_state is not None:
                FSMContractVerifier.verify_graph(fsm_cfg, initial_state)

        for saga in definition.sagas:
            SagaContractVerifier.verify_step_configs(_saga_config_of(saga))

    @staticmethod
    def verify_bundle_derivation(definition: AgentDefinition) -> None:
        """Assert ``definition.bundle()`` derives the expected runtime surface."""
        bundle = definition.bundle()
        expected_name = f"agent:{definition.name}"
        if bundle.name != expected_name:
            raise AgentContractViolation(
                f"Expected bundle name {expected_name!r}, got {bundle.name!r}."
            )

        expected_systems = (
            (1 if definition.fsm is not None else 0)
            + 2 * len(definition.sagas)
            + len(definition.extra_systems)
        )
        if len(bundle.systems) != expected_systems:
            raise AgentContractViolation(
                f"Agent {definition.name!r} derived {len(bundle.systems)} systems; "
                f"expected {expected_systems}."
            )

        expected_projections = (
            (1 if definition.fsm is not None else 0)
            + len(definition.sagas)
            + 1
            + len(definition.extra_projections)
        )
        if len(bundle.projections) != expected_projections:
            raise AgentContractViolation(
                f"Agent {definition.name!r} derived {len(bundle.projections)} "
                f"projections; expected {expected_projections}."
            )

        role_projections = [
            p
            for p in bundle.projections
            if isinstance(p, definition.role_projection_cls)
        ]
        if len(role_projections) != 1:
            raise AgentContractViolation(
                f"Agent {definition.name!r} expected exactly 1 "
                f"{definition.role_projection_cls.__name__}, found "
                f"{len(role_projections)}."
            )

    @staticmethod
    def verify_role_roundtrip(
        definition: AgentDefinition,
        *,
        agent_id: str = "contract-agent",
    ) -> None:
        """Assert ``RoleProjection`` round-trips ``RoleSpec`` through Gate 2."""
        bundle = definition.bundle(agent_id=agent_id)
        role_projection = next(
            (
                p
                for p in bundle.projections
                if isinstance(p, definition.role_projection_cls)
            ),
            None,
        )
        if role_projection is None:
            raise AgentContractViolation(
                f"Agent {definition.name!r} bundle has no "
                f"{definition.role_projection_cls.__name__}."
            )

        world = (
            WorldBuilder()
            .with_agent(
                AgentViewBuilder(agent_id)
                .with_trigger(definition.role_event_type)
                .build()
            )
            .build()
        )
        event = Event.create(
            event_type=definition.role_event_type,
            agent_id=agent_id,
            event_class="domain",
            correlation=CorrelationContext.new(),
            data={
                "persona": definition.persona.persona,
                "instructions": "contract-check",
            },
        )
        projected = role_projection(world, [event])
        view = projected.get_agent(agent_id)
        role = view.get_component(RoleComponent) if view is not None else None
        if role is None:
            raise AgentContractViolation(
                f"RoleProjection for agent {definition.name!r} did not "
                f"materialise RoleComponent on {definition.role_event_type!r}."
            )
        if tuple(role.allowed_tools) != definition.persona.allowed_tools:
            raise AgentContractViolation(
                f"Projected allowed_tools {tuple(role.allowed_tools)!r} does not "
                f"match RoleSpec.allowed_tools {definition.persona.allowed_tools!r}."
            )
        for tool in definition.persona.allowed_tools:
            if not has_tool_access(role, tool):
                raise AgentContractViolation(
                    f"Gate 2 denied declared tool {tool!r} for agent "
                    f"{definition.name!r}."
                )
        if has_tool_access(role, _DISALLOWED_TOOL_PROBE):
            raise AgentContractViolation(
                f"Gate 2 admitted undeclared probe tool for agent {definition.name!r}."
            )

    @staticmethod
    def verify_fleet(definitions: Sequence[AgentDefinition]) -> None:
        """Assert a collection of agent definitions has no colliding names."""
        seen: set[str] = set()
        for definition in definitions:
            if definition.name in seen:
                raise AgentContractViolation(
                    f"Duplicate AgentDefinition name {definition.name!r} in fleet; "
                    f"ConcordoCatalog deduplicates by 'agent:<name>'."
                )
            seen.add(definition.name)

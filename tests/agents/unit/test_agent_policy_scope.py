# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Specs for F1: Gate 2 is fail-closed and the scope is explicit.

``has_tool_access(None, tool)`` is permissive, so an agent whose view
carries no ``RoleComponent`` may request any tool. The derived
``RoleProjection`` therefore seeds the declared policy onto every
in-scope view, and reads no event: the policy is static
configuration, so no runtime input can change it.

An unscoped projection would write one agent's allow-list onto every
agent in the dispatcher, where the last projection registered
silently wins, so ``runtime()`` and ``install()`` refuse to derive
without an explicit scope.
"""

from __future__ import annotations

import pytest

from kntgraph.agents import AgentDefinition, RoleProjection, ToolPolicy
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event import Event
from kntgraph.core.world import World
from kntgraph.infra.world_checkpoint import WorldCheckpoint
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.security.principal import Principal, PrincipalLevel
from kntgraph.testing import (
    AgentContractVerifier,
    AgentContractViolation,
    AgentViewBuilder,
    WorldBuilder,
)


def _definition(**overrides: object) -> AgentDefinition:
    """A minimal declaration whose policy allows two tools."""
    fields: dict[str, object] = {
        "name": "checkout",
        "policy": ToolPolicy(allowed_tools=("reserve_inventory", "charge_payment")),
    }
    fields.update(overrides)
    return AgentDefinition(**fields)  # type: ignore[arg-type]


def _world(*agent_ids: str) -> World:
    """A world holding one view per agent id, with no role component."""
    builder = WorldBuilder()
    for agent_id in agent_ids:
        builder = builder.with_agent(AgentViewBuilder(agent_id).build())
    return builder.build()


class _StubEventLog:
    """The minimal event-log surface the dispatcher's constructor uses.

    ``install`` only calls the dispatcher's registration API, so the
    log is never exercised -- the same pattern
    ``tests/agents/unit/test_declarative_agent.py`` uses.
    """

    async def read_after_cursor(
        self, agent_id: str, cursor: str
    ) -> tuple[list[Event], str]:
        return [], cursor

    async def list_agents(self) -> list[str]:
        return []

    async def append_batch(self, events: list[Event]) -> list[str]:
        return ["ok"] * len(events)


class _StubWorldStore:
    """The minimal world-store surface the dispatcher's constructor uses."""

    async def load(self, agent_id: str) -> WorldCheckpoint:
        return WorldCheckpoint(world=World.empty(), last_stream_id="-")

    async def save(self, agent_id: str, checkpoint: WorldCheckpoint) -> None:
        return None


def _dispatcher() -> ReactiveDispatcher:
    """A dispatcher with no systems, ready to receive an agent."""
    return ReactiveDispatcher(
        log=_StubEventLog(),
        world_store=_StubWorldStore(),
        systems=[],
    )


def _principal(agent_id: str) -> Principal:
    return Principal(
        agent_id=agent_id,
        level=PrincipalLevel.agent,
        tenant_id="tenant-a",
        key_id="key-1",
    )


class _NonSeedingRoleProjection(RoleProjection):
    """A projection that never installs the policy.

    This is the shape of the defect: the agent's view carries no
    ``RoleComponent``, and ``has_tool_access`` is permissive when no
    role is installed. The contract verifier must catch it.
    """

    def __call__(self, world: World, events: list[Event]) -> World:
        return world


def test_role_projection_seeds_the_policy_on_an_in_scope_view() -> None:
    """An in-scope agent is governed from the first fold."""
    definition = _definition()
    projection = definition.runtime(agent_id="agent-1").projections[-1]
    assert isinstance(projection, RoleProjection)

    view = projection(_world("agent-1"), []).get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None, (
        "no RoleComponent on an in-scope view: Gate 2 is fail-open, "
        "because has_tool_access(None, tool) returns True"
    )
    assert tuple(role.allowed_tools) == definition.policy.allowed_tools
    assert has_tool_access(role, "charge_payment") is True
    assert has_tool_access(role, "refund_payment") is False


def test_seeding_is_idempotent_once_the_policy_is_installed() -> None:
    """A view that already carries the policy is left alone."""
    projection = _definition().runtime(agent_id="agent-1").projections[-1]

    seeded = projection(_world("agent-1"), [])
    again = projection(seeded, [])

    assert again is seeded


def test_seeding_skips_an_in_scope_agent_without_a_view() -> None:
    """An id the base fold did not create a view for is not fatal."""
    projection = _definition().runtime(agent_id="agent-absent").projections[-1]
    world = _world("agent-1")

    assert projection(world, []) is world


def test_runtime_requires_an_explicit_scope() -> None:
    """An unscoped derivation would write this policy onto every agent."""
    with pytest.raises(ValueError, match="scope"):
        _definition().runtime()


def test_runtime_scoped_by_agent_id_leaves_other_agents_untouched() -> None:
    """Seeding must not widen an agent-id scope to the fleet."""
    projection = _definition().runtime(agent_id="agent-1").projections[-1]

    projected = projection(_world("agent-1", "agent-2"), [])

    scoped = projected.get_agent("agent-1")
    other = projected.get_agent("agent-2")
    assert scoped is not None and other is not None
    assert scoped.get_component(RoleComponent) is not None
    assert other.get_component(RoleComponent) is None


def test_install_without_scope_is_refused() -> None:
    """An install with no target is the clobbering case."""
    dispatcher = _dispatcher()

    with pytest.raises(ValueError, match="scope"):
        _definition().install(dispatcher)


def test_install_with_principal_and_agent_ids_stays_scoped() -> None:
    """Combining a principal with extra ids must not unscope the policy."""
    dispatcher = _dispatcher()

    _definition().install(
        dispatcher,
        principal=_principal("agent-1"),
        agent_ids=("agent-2",),
    )

    assert dispatcher._tracked_agents == {"agent-1", "agent-2"}
    projection = dispatcher._projections[-1]
    assert isinstance(projection, RoleProjection)

    projected = projection(_world("agent-1", "agent-2", "agent-3"), [])

    tracked = projected.get_agent("agent-2")
    untracked = projected.get_agent("agent-3")
    assert tracked is not None and untracked is not None
    assert tracked.get_component(RoleComponent) is not None
    assert untracked.get_component(RoleComponent) is None, (
        "an untracked agent received this agent's tool policy"
    )


def test_verifier_proves_the_seeded_policy() -> None:
    """The contract verifier must catch a projection that seeds nothing."""
    definition = _definition(role_projection_cls=_NonSeedingRoleProjection)

    with pytest.raises(AgentContractViolation):
        AgentContractVerifier.verify_role_roundtrip(definition)

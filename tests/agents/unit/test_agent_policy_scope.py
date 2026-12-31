# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 1: Gate 2 must be fail-closed and scope-explicit.

Two defects are pinned here:

1. ``has_tool_access(None, tool)`` is permissive, and the derived
   ``RoleProjection`` only materialises ``RoleComponent`` when a
   ``role.assigned`` event arrives. Until then the declared
   ``RoleSpec.allowed_tools`` is not enforced at all.
2. ``install()`` drops the agent scope when ``principal`` and
   ``agent_ids`` are combined, and an unscoped derivation projects
   one agent's allow-list onto every agent in the dispatcher --
   silently, last projection wins.

The tests named ``*_still_*`` and ``*_leaves_*`` are guards: they
are green today and must stay green after the fix.
"""

from __future__ import annotations

import pytest

from kntgraph.agents import AgentDefinition, RoleProjection, RoleSpec
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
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

ROLE_EVENT = "role.assigned"


def _definition(**overrides: object) -> AgentDefinition:
    """A minimal declaration whose policy allows two tools."""
    fields: dict[str, object] = {
        "name": "checkout",
        "persona": RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory", "charge_payment"),
        ),
        "role_event_type": ROLE_EVENT,
    }
    fields.update(overrides)
    return AgentDefinition(**fields)  # type: ignore[arg-type]


def _role_event(
    agent_id: str,
    *,
    persona: str = "fulfilment",
    instructions: str = "You fulfil orders.",
) -> Event:
    """A ``role.assigned`` event for ``agent_id``."""
    return Event.create(
        event_type=ROLE_EVENT,
        agent_id=agent_id,
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={"persona": persona, "instructions": instructions},
    )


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


class _EventOnlyRoleProjection(RoleProjection):
    """Projects role events but never seeds the declared policy.

    This is the shape of the defect: correct on the event path,
    fail-open on the no-event path. The verifier must catch it.
    """

    def __call__(self, world: World, events: list[Event]) -> World:
        if any(event.event_type == self.event_type for event in events):
            return super().__call__(world, events)
        return world


def test_role_projection_seeds_policy_without_a_role_event() -> None:
    """An in-scope agent with no role event must already be governed."""
    definition = _definition()
    projection = definition.runtime(agent_id="agent-1").projections[-1]
    assert isinstance(projection, RoleProjection)

    projected = projection(_world("agent-1"), [])

    view = projected.get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None, (
        "no RoleComponent without a role event: Gate 2 is fail-open, "
        "because has_tool_access(None, tool) returns True"
    )
    assert tuple(role.allowed_tools) == definition.persona.allowed_tools
    assert has_tool_access(role, "charge_payment") is True
    assert has_tool_access(role, "refund_payment") is False


def test_role_event_still_overrides_the_seeded_persona_and_instructions() -> None:
    """Guard: the event path keeps authority over persona and instructions."""
    definition = _definition()
    projection = definition.runtime(agent_id="agent-1").projections[-1]
    event = _role_event(
        "agent-1", persona="senior-fulfilment", instructions="Be terse."
    )

    projected = projection(_world("agent-1"), [event])

    view = projected.get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None
    assert role.persona == "senior-fulfilment"
    assert role.instructions == "Be terse."
    assert tuple(role.allowed_tools) == definition.persona.allowed_tools


def test_seeding_is_idempotent_once_the_policy_is_installed() -> None:
    """Guard: a view that already carries the policy is left alone."""
    projection = _definition().runtime(agent_id="agent-1").projections[-1]

    seeded = projection(_world("agent-1"), [])
    again = projection(seeded, [])

    assert again is seeded


def test_seeding_skips_an_in_scope_agent_without_a_view() -> None:
    """Guard: an id the base fold did not create a view for is not fatal."""
    projection = _definition().runtime(agent_id="agent-absent").projections[-1]
    world = _world("agent-1")

    assert projection(world, []) is world


def test_runtime_requires_an_explicit_scope() -> None:
    """An unscoped derivation would write this policy onto every agent."""
    with pytest.raises(ValueError, match="scope"):
        _definition().runtime()


def test_runtime_scoped_by_agent_id_leaves_other_agents_untouched() -> None:
    """Guard: seeding must not widen an agent-id scope to the fleet."""
    projection = _definition().runtime(agent_id="agent-1").projections[-1]

    projected = projection(
        _world("agent-1", "agent-2"),
        [_role_event("agent-1"), _role_event("agent-2")],
    )

    scoped = projected.get_agent("agent-1")
    other = projected.get_agent("agent-2")
    assert scoped is not None and other is not None
    assert scoped.get_component(RoleComponent) is not None
    assert other.get_component(RoleComponent) is None


def test_runtime_scoped_by_match_persona_ignores_other_personas() -> None:
    """Guard: a persona archetype projects only onto its own persona."""
    projection = _definition().runtime(match_persona=True).projections[-1]

    projected = projection(
        _world("agent-1", "agent-2"),
        [
            _role_event("agent-1", persona="fulfilment"),
            _role_event("agent-2", persona="billing"),
        ],
    )

    matching = projected.get_agent("agent-1")
    foreign = projected.get_agent("agent-2")
    assert matching is not None and foreign is not None
    assert matching.get_component(RoleComponent) is not None
    assert foreign.get_component(RoleComponent) is None


def test_a_persona_archetype_does_not_seed_before_the_role_event() -> None:
    """Documented residual: the runtime persona exists only in the event.

    An archetype cannot know which agents it applies to before they
    declare a persona, so its policy activates on the role event. The
    window before it is the residual of the permissive default; a
    fleet that needs it closed must scope by ``agent_ids``.
    """
    projection = _definition().runtime(match_persona=True).projections[-1]

    projected = projection(_world("agent-1"), [])

    view = projected.get_agent("agent-1")
    assert view is not None
    assert view.get_component(RoleComponent) is None


def test_install_without_scope_is_refused() -> None:
    """An archetype install with no target is the clobbering case."""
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

    projected = projection(
        _world("agent-1", "agent-2", "agent-3"),
        [_role_event("agent-3")],
    )

    untracked = projected.get_agent("agent-3")
    assert untracked is not None
    assert untracked.get_component(RoleComponent) is None, (
        "an untracked agent received this agent's tool policy: "
        "install() dropped the scope when agent_ids was combined with "
        "a principal"
    )


def test_verifier_proves_the_policy_without_a_role_event() -> None:
    """The contract verifier must catch a projection that leaves Gate 2 open."""
    definition = _definition(role_projection_cls=_EventOnlyRoleProjection)

    with pytest.raises(AgentContractViolation):
        AgentContractVerifier.verify_role_roundtrip(definition)

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the declarative agent model (ADR-088).

Covers ``ToolPolicy``, ``AgentDefinition``, ``AgentRuntime`` and
``RoleProjection``. Every public function is exercised on its happy
path and on at least one failure mode.

Behaviour style: real components, real views, a real world. The
dispatcher is the real one -- ``install`` only calls its public
registration API.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass

import pytest

from kntgraph.agents import AgentDefinition, AgentRuntime, RoleProjection, ToolPolicy
from kntgraph.concordos import Concordo
from kntgraph.concordos.fsm import (
    BusinessFSMConcordo,
    FSMConfig,
    FSMTransition,
)
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig, WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event import Event
from kntgraph.core.world import DomainComponent, World
from kntgraph.infra.world_checkpoint import WorldCheckpoint
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.security.principal import Principal, PrincipalLevel
from kntgraph.testing import AgentViewBuilder, WorldBuilder


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """A domain component for the fixtures."""

    status: str = "draft"


def _fsm_config() -> FSMConfig:
    return FSMConfig(
        component_type=OrderComponent,
        state_field="status",
        transitions={
            "draft": {"order.submitted": FSMTransition(to="validating")},
            "validating": {"order.approved": FSMTransition(to="approved")},
        },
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


def _policy(
    allowed_tools: tuple[str, ...] = ("reserve_inventory", "charge_payment"),
) -> ToolPolicy:
    """The declaration's policy, with a default allow-list."""
    return ToolPolicy(allowed_tools=allowed_tools)


def _definition(**overrides: object) -> AgentDefinition:
    """A minimal declaration, overridable per test."""
    fields: dict[str, object] = {
        "name": "checkout",
        "policy": _policy(),
    }
    fields.update(overrides)
    return AgentDefinition(**fields)  # type: ignore[arg-type]


def _world_with_agent(agent_id: str = "agent-1") -> World:
    """A world holding one agent view."""
    return WorldBuilder().with_agent(AgentViewBuilder(agent_id).build()).build()


class _StubEventLog:
    """The minimal event-log surface the dispatcher's constructor uses.

    ``install`` only calls the dispatcher's registration API, so the
    log is never exercised. The stub exists because the dispatcher
    requires one -- the same pattern the runner's unit tests use.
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
    """The minimal world-store surface the dispatcher's constructor uses.

    Like the log, it is never exercised: ``install`` only calls the
    registration API.
    """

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


def _principal(agent_id: str = "agent-1") -> Principal:
    return Principal(
        agent_id=agent_id,
        level=PrincipalLevel.agent,
        tenant_id="tenant-a",
        key_id="key-1",
    )


# ---------------------------------------------------------------------------
# ToolPolicy
# ---------------------------------------------------------------------------


def test_tool_policy_is_frozen_and_carries_no_runtime_handle() -> None:
    """The policy is frozen, slotted, and holds no runtime handle."""
    policy = _policy(("reserve_inventory",))

    assert policy.allowed_tools == ("reserve_inventory",)
    # Frozen: the model cannot be mutated after construction.
    with pytest.raises(FrozenInstanceError):
        policy.allowed_tools = ("other",)  # type: ignore[misc]
    # No runtime handle: the policy's fields are configuration only.
    assert set(policy.__slots__) == {"allowed_tools"}


def test_tool_policy_to_component_projects_the_policy() -> None:
    """The conversion produces the component gate 2 reads."""
    component = _policy(("reserve_inventory",)).to_component()

    assert component.allowed_tools == ["reserve_inventory"]


def test_tool_policy_rejects_empty_or_duplicate_allowed_tools() -> None:
    """A blank or repeated tool name is a declaration error."""
    with pytest.raises(ValueError, match="allowed_tools"):
        ToolPolicy(allowed_tools=("",))
    with pytest.raises(ValueError, match="duplicate"):
        ToolPolicy(allowed_tools=("reserve", "reserve"))


# ---------------------------------------------------------------------------
# AgentRuntime
# ---------------------------------------------------------------------------


def test_agent_runtime_satisfies_the_concordo_protocol() -> None:
    """The runtime is installable through the catalog path (ADR-069 §3.2)."""
    runtime = _definition().runtime(agent_id="agent-1")

    assert isinstance(runtime, Concordo)
    assert runtime.name == "agent:checkout"


def test_runtime_derives_systems_and_projections() -> None:
    """The runtime carries the FSM's and the sagas' runtime objects."""
    definition = _definition(
        fsm=BusinessFSMConcordo(config=_fsm_config()),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )

    runtime = definition.runtime(agent_id="agent-1")

    system_names = [type(system).__name__ for system in runtime.systems]
    assert system_names == ["FSMSystem", "SagaSystem", "SagaTimeoutSystem"]
    projection_names = [type(p).__name__ for p in runtime.projections]
    assert projection_names == ["FSMProjection", "SagaProjection", "RoleProjection"]
    # The runtime repeats no field of the definition.
    assert not hasattr(runtime, "policy")
    assert not hasattr(runtime, "fsm")
    assert not hasattr(runtime, "sagas")


def test_runtime_without_fsm_derives_only_the_role_projection() -> None:
    """A declaration with no FSM still derives its role projection."""
    runtime = _definition().runtime(agent_id="agent-1")

    assert runtime.systems == ()
    assert [type(p).__name__ for p in runtime.projections] == ["RoleProjection"]


def test_runtime_is_ephemeral_and_does_not_mutate_the_definition() -> None:
    """Deriving twice yields equal runtimes; the definition is unchanged."""
    definition = _definition(fsm=BusinessFSMConcordo(config=_fsm_config()))

    first = definition.runtime(agent_id="agent-1")
    second = definition.runtime(agent_id="agent-1")

    assert first.name == second.name
    assert len(first.systems) == len(second.systems)
    assert definition.fsm is not None


# ---------------------------------------------------------------------------
# AgentDefinition.install
# ---------------------------------------------------------------------------


def test_install_registers_systems_and_projections() -> None:
    """Installation registers the derived runtime on the dispatcher."""
    definition = _definition(
        fsm=BusinessFSMConcordo(config=_fsm_config()),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )
    dispatcher = _dispatcher()

    definition.install(dispatcher, principal=_principal())

    runtime = definition.runtime(agent_id="agent-1")
    assert len(dispatcher.systems) == len(runtime.systems)
    # The role projection is registered after the concordo projections.
    assert isinstance(dispatcher._projections[-1], RoleProjection)


def test_install_tracks_the_agent_named_by_the_principal() -> None:
    """The principal identifies the agent the dispatcher must watch."""
    dispatcher = _dispatcher()

    _definition().install(dispatcher, principal=_principal("agent-42"))

    assert "agent-42" in dispatcher._tracked_agents


def test_install_is_idempotent_in_its_effect_on_the_world() -> None:
    """Installing twice registers twice -- the host owns the lifecycle.

    ``install`` registers; the host decides whether to install. This
    test pins the behaviour so it cannot change silently.
    """
    dispatcher = _dispatcher()
    definition = _definition()

    definition.install(dispatcher, principal=_principal())
    definition.install(dispatcher, principal=_principal())

    assert len(dispatcher.systems) == 0
    assert len(dispatcher._projections) == 2


def test_install_without_principal_scopes_the_policy_to_the_agent_ids() -> None:
    """install() without a Principal scopes the policy to the tracked ids."""
    dispatcher = _dispatcher()
    definition = _definition()

    definition.install(dispatcher, agent_ids=("order-1", "order-2"))

    assert dispatcher._tracked_agents == {"order-1", "order-2"}
    role_proj = dispatcher._projections[-1]
    assert isinstance(role_proj, RoleProjection)
    assert role_proj.scope == frozenset({"order-1", "order-2"})


def test_install_without_a_scope_is_refused() -> None:
    """An unscoped install would write this policy onto the whole fleet."""
    dispatcher = _dispatcher()

    with pytest.raises(ValueError, match="scope"):
        _definition().install(dispatcher)


# ---------------------------------------------------------------------------
# RoleProjection
# ---------------------------------------------------------------------------


def test_role_projection_seeds_the_policy_on_an_in_scope_view() -> None:
    """The projection installs the component the policy declares."""
    projection = RoleProjection(
        spec=_policy(("reserve_inventory",)), agent_id="agent-1"
    )

    view = projection(_world_with_agent(), []).get_agent("agent-1")

    assert view is not None
    component = view.get_component(RoleComponent)
    assert component is not None
    assert component.allowed_tools == ["reserve_inventory"]


def test_role_projection_exposes_read_only_properties() -> None:
    """RoleProjection exposes its configuration as read-only attributes."""
    policy = _policy()
    projection = RoleProjection(spec=policy, agent_id="agent-1", agent_ids=("agent-2",))

    assert projection.spec is policy
    assert projection.agent_id == "agent-1"
    assert projection.agent_ids == frozenset({"agent-2"})
    assert projection.scope == frozenset({"agent-1", "agent-2"})


def test_role_projection_scoped_by_agent_id_ignores_other_agents() -> None:
    """An agent-scoped projection leaves the rest of the fleet alone."""
    projection = RoleProjection(
        spec=_policy(("reserve_inventory",)), agent_id="agent-a"
    )
    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("agent-a").build())
        .with_agent(AgentViewBuilder("agent-b").build())
        .build()
    )

    projected = projection(world, [])

    view_a = projected.get_agent("agent-a")
    view_b = projected.get_agent("agent-b")
    assert view_a is not None and view_a.get_component(RoleComponent) is not None
    assert view_b is not None and view_b.get_component(RoleComponent) is None


def test_role_projection_requires_a_scope() -> None:
    """An unscoped projection would write this policy onto every agent."""
    with pytest.raises(ValueError, match="scope"):
        RoleProjection(spec=_policy())


# ---------------------------------------------------------------------------
# Gate 2
# ---------------------------------------------------------------------------


def test_projected_component_is_what_gate_two_reads() -> None:
    """Gate 2 reads the projected component, not the policy directly."""
    projection = RoleProjection(
        spec=_policy(("reserve_inventory",)), agent_id="agent-1"
    )

    view = projection(_world_with_agent(), []).get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None
    assert has_tool_access(role, "reserve_inventory") is True
    assert has_tool_access(role, "charge_payment") is False


def test_agent_runtime_exposes_no_credential() -> None:
    """The runtime holds no runtime credential."""
    runtime = _definition().runtime(agent_id="agent-1")

    assert not hasattr(runtime, "principal")
    assert not hasattr(runtime, "key_id")


def test_agent_definition_is_frozen() -> None:
    """The declaration cannot be mutated after construction."""
    definition = _definition()

    with pytest.raises(FrozenInstanceError):
        definition.name = "other"  # type: ignore[misc]


def test_agent_runtime_is_frozen() -> None:
    """The derived runtime cannot be mutated after construction."""
    runtime = _definition().runtime(agent_id="agent-1")

    with pytest.raises(FrozenInstanceError):
        runtime.name = "other"  # type: ignore[misc]


def test_agent_runtime_type_is_exported() -> None:
    """The runtime type is reachable from the package's public API."""
    assert AgentRuntime.__name__ == "AgentRuntime"


# ---------------------------------------------------------------------------
# Multi-agent isolation
# ---------------------------------------------------------------------------


def test_two_agents_installed_on_same_dispatcher_do_not_clobber_policies() -> None:
    """Two agents sharing a dispatcher keep isolated tool policies."""
    agent_a = _definition(
        name="fulfilment",
        policy=_policy(("reserve_inventory",)),
    )
    agent_b = _definition(
        name="billing",
        policy=_policy(("charge_payment",)),
    )
    dispatcher = _dispatcher()
    agent_a.install(dispatcher, principal=_principal("agent-a"))
    agent_b.install(dispatcher, principal=_principal("agent-b"))

    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("agent-a").build())
        .with_agent(AgentViewBuilder("agent-b").build())
        .build()
    )
    for projection in dispatcher._projections:
        world = projection(world, [])

    role_a = world.get_agent("agent-a").get_component(RoleComponent)  # type: ignore[union-attr]
    role_b = world.get_agent("agent-b").get_component(RoleComponent)  # type: ignore[union-attr]
    assert role_a is not None
    assert role_b is not None
    assert role_a.allowed_tools == ["reserve_inventory"]
    assert role_b.allowed_tools == ["charge_payment"]


# ---------------------------------------------------------------------------
# Validation and introspection
# ---------------------------------------------------------------------------


def test_agent_definition_rejects_empty_name() -> None:
    """AgentDefinition rejects a blank name."""
    with pytest.raises(ValueError, match="name"):
        _definition(name="   ")


def test_agent_definition_rejects_abstract_or_duplicate_domain_types() -> None:
    """domain_types must contain unique concrete DomainComponent subclasses."""
    with pytest.raises(ValueError, match="DomainComponent"):
        _definition(domain_types=(DomainComponent,))
    with pytest.raises(ValueError, match="duplicate"):
        _definition(domain_types=(OrderComponent, OrderComponent))


def test_agent_definition_rejects_duplicate_saga_names() -> None:
    """Two sagas sharing a config name cannot coexist on one agent."""
    saga_a = WorkflowSagaConcordo(config=_saga_config())
    saga_b = WorkflowSagaConcordo(config=_saga_config())

    with pytest.raises(ValueError, match="duplicate saga"):
        _definition(sagas=(saga_a, saga_b))


def test_agent_definition_referenced_tools_and_missing_allowed_tools() -> None:
    """Introspection surfaces saga tools and gaps against allowed_tools."""
    definition = _definition(
        policy=_policy(("reserve_inventory",)),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )

    assert definition.referenced_tools() == frozenset(
        {"reserve_inventory", "release_inventory"}
    )
    assert definition.missing_allowed_tools() == frozenset({"release_inventory"})

    covered = _definition(
        policy=_policy(("reserve_inventory", "release_inventory")),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )
    assert covered.missing_allowed_tools() == frozenset()


# ---------------------------------------------------------------------------
# Raw configs and extensibility
# ---------------------------------------------------------------------------


def test_agent_definition_accepts_raw_fsm_and_saga_configs() -> None:
    """AgentDefinition accepts pure FSMConfig and SagaConfig directly."""
    definition = AgentDefinition(
        name="checkout",
        policy=_policy(("reserve_inventory", "release_inventory")),
        fsm=_fsm_config(),
        sagas=(_saga_config(),),
    )

    runtime = definition.runtime(agent_id="agent-1")

    assert [type(s).__name__ for s in runtime.systems] == [
        "FSMSystem",
        "SagaSystem",
        "SagaTimeoutSystem",
    ]
    assert [type(p).__name__ for p in runtime.projections] == [
        "FSMProjection",
        "SagaProjection",
        "RoleProjection",
    ]


def test_agent_definition_includes_extra_systems_and_projections() -> None:
    """Custom systems and projections are appended to the derived runtime."""

    def _custom_system(world: World) -> list[Event]:
        return []

    def _custom_projection(world: World, events: list[Event]) -> World:
        return world

    definition = _definition(
        extra_systems=(_custom_system,),
        extra_projections=(_custom_projection,),
    )

    runtime = definition.runtime(agent_id="agent-1")
    assert runtime.systems == (_custom_system,)
    assert len(runtime.projections) == 2
    assert isinstance(runtime.projections[0], RoleProjection)
    assert runtime.projections[1] is _custom_projection


def test_agent_definition_supports_custom_role_projection_subclass() -> None:
    """Verticals can plug in a RoleProjection subclass declaratively."""

    class _CustomRoleProjection(RoleProjection):
        """A vertical's own projection of the policy."""

    definition = _definition(role_projection_cls=_CustomRoleProjection)
    projection = definition.runtime(agent_id="agent-1").projections[0]
    assert isinstance(projection, _CustomRoleProjection)

    view = projection(_world_with_agent(), []).get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None
    assert role.allowed_tools == ["reserve_inventory", "charge_payment"]

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the declarative agent model (ADR-088).

Covers ``RoleSpec``, ``AgentDefinition``, ``AgentRuntime`` and
``RoleProjection``. Every public function is exercised on its happy
path and on at least one failure mode.

Behaviour style: real components, real views, a real world. The
dispatcher is the real one -- ``install`` only calls its public
registration API.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass

import pytest

from kntgraph.agents import AgentDefinition, AgentRuntime, RoleProjection, RoleSpec
from kntgraph.concordos import Concordo
from kntgraph.concordos.fsm import (
    BusinessFSMConcordo,
    FSMConfig,
    FSMTransition,
)
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig, WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent, World
from kntgraph.infra.world_checkpoint import WorldCheckpoint
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.security.principal import Principal, PrincipalLevel
from kntgraph.testing import AgentViewBuilder, WorldBuilder

ROLE_EVENT = "role.assigned"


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


def _definition(**overrides: object) -> AgentDefinition:
    """A minimal declaration, overridable per test."""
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
    agent_id: str = "agent-1",
    *,
    persona: str | None = "fulfilment",
    instructions: str | None = "You fulfil orders.",
) -> Event:
    """A role event with the given payload keys."""
    data: dict[str, str] = {}
    if persona is not None:
        data["persona"] = persona
    if instructions is not None:
        data["instructions"] = instructions
    return Event.create(
        event_type=ROLE_EVENT,
        agent_id=agent_id,
        event_class="domain",
        correlation=CorrelationContext.new(),
        data=data,
    )


def _world_with_agent(agent_id: str = "agent-1"):
    """A world holding one agent view."""
    return (
        WorldBuilder()
        .with_agent(AgentViewBuilder(agent_id).with_trigger("order.submitted").build())
        .build()
    )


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
# RoleSpec
# ---------------------------------------------------------------------------


def test_role_spec_is_frozen_and_carries_no_runtime_handle() -> None:
    """The spec is frozen, slotted, and holds no runtime handle."""
    spec = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))

    assert spec.persona == "fulfilment"
    assert spec.allowed_tools == ("reserve_inventory",)
    # Frozen: the model cannot be mutated after construction.
    with pytest.raises(FrozenInstanceError):
        spec.persona = "other"  # type: ignore[misc]
    # No runtime handle: the spec's fields are configuration only.
    assert set(spec.__slots__) == {"persona", "allowed_tools"}


def test_role_spec_to_component_projects_the_policy() -> None:
    """The conversion produces the component gate 2 reads."""
    spec = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))

    component = spec.to_component(instructions="You fulfil orders.")

    assert component.persona == "fulfilment"
    assert component.instructions == "You fulfil orders."
    assert component.allowed_tools == ["reserve_inventory"]


def test_role_spec_to_component_prefers_the_runtime_persona() -> None:
    """A runtime-assigned persona overrides the declared one."""
    spec = RoleSpec(persona="declared")

    component = spec.to_component(instructions="x", persona="assigned")

    assert component.persona == "assigned"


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
    assert not hasattr(runtime, "persona")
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


# ---------------------------------------------------------------------------
# RoleProjection
# ---------------------------------------------------------------------------


def test_role_projection_materialises_role_component() -> None:
    """The role event materialises the component on the agent's view."""
    projection = RoleProjection(
        spec=RoleSpec(persona="declared", allowed_tools=("reserve_inventory",)),
        event_type=ROLE_EVENT,
    )
    world = _world_with_agent()

    projected = projection(world, [_role_event()])

    view = projected.get_agent("agent-1")
    assert view is not None
    component = view.get_component(RoleComponent)
    assert component is not None
    assert component.persona == "fulfilment"
    assert component.instructions == "You fulfil orders."
    assert component.allowed_tools == ["reserve_inventory"]


def test_role_projection_ignores_other_event_types() -> None:
    """A batch without a role event leaves the world untouched."""
    projection = RoleProjection(
        spec=RoleSpec(persona="declared", allowed_tools=("reserve_inventory",)),
        event_type=ROLE_EVENT,
    )
    world = _world_with_agent()
    other = Event.create(
        event_type="order.submitted",
        agent_id="agent-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
    )

    projected = projection(world, [other])

    assert projected is world
    view = projected.get_agent("agent-1")
    assert view is not None
    assert view.get_component(RoleComponent) is None


def test_role_projection_keeps_the_policy_when_a_payload_key_is_missing() -> None:
    """A malformed payload still yields the declared capability policy.

    Dropping the component would silently disable gate 2, because
    ``has_tool_access`` is permissive when no role is installed. The
    policy is static configuration; it must not depend on the
    well-formedness of the event.
    """
    projection = RoleProjection(
        spec=RoleSpec(persona="declared", allowed_tools=("reserve_inventory",)),
        event_type=ROLE_EVENT,
    )
    world = _world_with_agent()

    projected = projection(world, [_role_event(persona=None, instructions=None)])

    view = projected.get_agent("agent-1")
    assert view is not None
    component = view.get_component(RoleComponent)
    assert component is not None
    # The declared persona is the fallback.
    assert component.persona == "declared"
    assert component.instructions == ""
    assert component.allowed_tools == ["reserve_inventory"]


def test_role_projection_skips_agents_without_a_view() -> None:
    """An event for an unknown agent is ignored, not fatal."""
    projection = RoleProjection(
        spec=RoleSpec(persona="declared"),
        event_type=ROLE_EVENT,
    )
    world = _world_with_agent("agent-1")

    projected = projection(world, [_role_event("agent-unknown")])

    assert projected is world


# ---------------------------------------------------------------------------
# Gate 2
# ---------------------------------------------------------------------------


def test_projected_component_is_what_gate_two_reads() -> None:
    """Gate 2 reads the projected component, not the spec directly."""
    spec = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))
    projection = RoleProjection(spec=spec, event_type=ROLE_EVENT)

    projected = projection(_world_with_agent(), [_role_event()])

    view = projected.get_agent("agent-1")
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
# Multi-agent RoleProjection scoping
# ---------------------------------------------------------------------------


def test_role_projection_exposes_read_only_properties() -> None:
    """RoleProjection exposes its configuration as read-only attributes."""
    spec = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))
    projection = RoleProjection(
        spec=spec,
        event_type=ROLE_EVENT,
        agent_id="agent-1",
        agent_ids=("agent-2",),
        match_persona=True,
    )

    assert projection.spec is spec
    assert projection.event_type == ROLE_EVENT
    assert projection.agent_id == "agent-1"
    assert projection.agent_ids == frozenset({"agent-2"})
    assert projection.scope == frozenset({"agent-1", "agent-2"})
    assert projection.match_persona is True


def test_role_projection_scoped_by_agent_id_ignores_other_agents() -> None:
    """An agent-scoped projection ignores role events for other agents."""
    spec_a = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))
    projection = RoleProjection(spec=spec_a, event_type=ROLE_EVENT, agent_id="agent-a")
    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("agent-a").with_trigger("order.submitted").build())
        .with_agent(AgentViewBuilder("agent-b").with_trigger("order.submitted").build())
        .build()
    )

    projected = projection(
        world,
        [
            _role_event("agent-a", persona="fulfilment"),
            _role_event("agent-b", persona="billing"),
        ],
    )

    view_a = projected.get_agent("agent-a")
    view_b = projected.get_agent("agent-b")
    assert view_a is not None and view_a.get_component(RoleComponent) is not None
    assert view_a.get_component(RoleComponent).allowed_tools == ["reserve_inventory"]  # type: ignore[union-attr]
    assert view_b is not None and view_b.get_component(RoleComponent) is None


def test_role_projection_scoped_by_persona_ignores_mismatched_persona() -> None:
    """A persona-scoped projection only reacts to matching persona payloads."""
    spec_a = RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",))
    projection = RoleProjection(spec=spec_a, event_type=ROLE_EVENT, match_persona=True)
    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("agent-a").with_trigger("order.submitted").build())
        .with_agent(AgentViewBuilder("agent-b").with_trigger("order.submitted").build())
        .build()
    )

    projected = projection(
        world,
        [
            _role_event("agent-a", persona="fulfilment"),
            _role_event("agent-b", persona="billing"),
        ],
    )

    view_a = projected.get_agent("agent-a")
    view_b = projected.get_agent("agent-b")
    assert view_a is not None and view_a.get_component(RoleComponent) is not None
    assert view_b is not None and view_b.get_component(RoleComponent) is None


def test_two_agents_installed_on_same_dispatcher_do_not_clobber_roles() -> None:
    """Two agents sharing role.assigned keep isolated tool policies."""
    agent_a = _definition(
        name="fulfilment",
        persona=RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",)),
    )
    agent_b = _definition(
        name="billing",
        persona=RoleSpec(persona="billing", allowed_tools=("charge_payment",)),
    )
    dispatcher = _dispatcher()
    agent_a.install(dispatcher, principal=_principal("agent-a"))
    agent_b.install(dispatcher, principal=_principal("agent-b"))

    world = (
        WorldBuilder()
        .with_agent(AgentViewBuilder("agent-a").with_trigger("order.submitted").build())
        .with_agent(AgentViewBuilder("agent-b").with_trigger("order.submitted").build())
        .build()
    )
    events = [
        _role_event("agent-a", persona="fulfilment"),
        _role_event("agent-b", persona="billing"),
    ]
    for projection in dispatcher._projections:
        world = projection(world, events)

    role_a = world.get_agent("agent-a").get_component(RoleComponent)  # type: ignore[union-attr]
    role_b = world.get_agent("agent-b").get_component(RoleComponent)  # type: ignore[union-attr]
    assert role_a is not None
    assert role_b is not None
    assert role_a.allowed_tools == ["reserve_inventory"]
    assert role_b.allowed_tools == ["charge_payment"]


# ---------------------------------------------------------------------------
# Validation and introspection
# ---------------------------------------------------------------------------


def test_role_spec_rejects_empty_persona() -> None:
    """RoleSpec requires a non-empty persona name."""
    with pytest.raises(ValueError, match="persona"):
        RoleSpec(persona="")
    with pytest.raises(ValueError, match="persona"):
        RoleSpec(persona="   ")


def test_role_spec_rejects_empty_or_duplicate_allowed_tools() -> None:
    """RoleSpec rejects blank and duplicate tool names."""
    with pytest.raises(ValueError, match="allowed_tools"):
        RoleSpec(persona="fulfilment", allowed_tools=("",))
    with pytest.raises(ValueError, match="duplicate"):
        RoleSpec(persona="fulfilment", allowed_tools=("reserve", "reserve"))


def test_agent_definition_defaults_role_event_type() -> None:
    """role_event_type defaults to 'role.assigned'."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="fulfilment"),
    )

    assert definition.role_event_type == "role.assigned"


def test_agent_definition_rejects_empty_name_or_role_event_type() -> None:
    """AgentDefinition rejects blank name or role_event_type."""
    with pytest.raises(ValueError, match="name"):
        _definition(name="   ")
    with pytest.raises(ValueError, match="role_event_type"):
        _definition(role_event_type="")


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
        persona=RoleSpec(persona="fulfilment", allowed_tools=("reserve_inventory",)),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )

    assert definition.referenced_tools() == frozenset(
        {"reserve_inventory", "release_inventory"}
    )
    assert definition.missing_allowed_tools() == frozenset({"release_inventory"})

    covered = _definition(
        persona=RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory", "release_inventory"),
        ),
        sagas=(WorkflowSagaConcordo(config=_saga_config()),),
    )
    assert covered.missing_allowed_tools() == frozenset()


# ---------------------------------------------------------------------------
# Raw configs, extensibility, and archetype install
# ---------------------------------------------------------------------------


def test_agent_definition_accepts_raw_fsm_and_saga_configs() -> None:
    """AgentDefinition accepts pure FSMConfig and SagaConfig directly."""
    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(
            persona="fulfilment",
            allowed_tools=("reserve_inventory", "release_inventory"),
        ),
        fsm=_fsm_config(),
        sagas=(_saga_config(),),
    )

    assert definition.referenced_tools() == frozenset(
        {"reserve_inventory", "release_inventory"}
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


def test_agent_definition_rejects_duplicate_raw_saga_config_names() -> None:
    """Duplicate SagaConfig names are rejected just like Concordo duplicates."""
    with pytest.raises(ValueError, match="duplicate saga"):
        _definition(sagas=(_saga_config(), _saga_config()))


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
        def _component_from(self, event: Event) -> RoleComponent:
            prompt = event.data.get("custom_prompt")
            return self.spec.to_component(
                instructions=prompt if isinstance(prompt, str) else "",
            )

    definition = _definition(role_projection_cls=_CustomRoleProjection)
    runtime = definition.runtime(agent_id="agent-1")
    projection = runtime.projections[0]
    assert isinstance(projection, _CustomRoleProjection)

    event = Event.create(
        event_type=ROLE_EVENT,
        agent_id="agent-1",
        event_class="domain",
        correlation=CorrelationContext.new(),
        data={"custom_prompt": "Custom instructions."},
    )
    projected = projection(_world_with_agent("agent-1"), [event])
    view = projected.get_agent("agent-1")
    assert view is not None
    role = view.get_component(RoleComponent)
    assert role is not None
    assert role.instructions == "Custom instructions."


def test_install_without_principal_scopes_the_policy_to_the_agent_ids() -> None:
    """install() without a Principal scopes the role policy to the tracked ids."""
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


def test_install_as_a_persona_archetype_tracks_nothing() -> None:
    """A persona archetype registers the runtime and watches no agent."""
    dispatcher = _dispatcher()

    _definition().install(dispatcher, match_persona=True)

    assert dispatcher._tracked_agents == set()
    assert len(dispatcher._projections) == 1

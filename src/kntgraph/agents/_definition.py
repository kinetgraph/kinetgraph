# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._definition -- the declarative model of an agent (ADR-088).

``RoleSpec`` carries the persona and the capability policy;
``AgentDefinition`` carries the agent itself.

The definition holds no runtime handle -- no dispatcher, no
credential, no derived state. The runtime is derived from it by
:meth:`AgentDefinition.runtime`.

See ADR-088 §2.2 and §3.4.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kntgraph.agents._projection import RoleProjection
from kntgraph.agents._runtime import AgentRuntime, derive_runtime
from kntgraph.concordos.fsm import (
    BusinessFSMConcordo,
    FSMConfig,
    tool_name_from_entry_event,
)
from kntgraph.concordos.saga import SagaConfig, WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world.component import DomainComponent

if TYPE_CHECKING:
    from kntgraph.core.clock import Clock
    from kntgraph.core.system import WorldSystem
    from kntgraph.runner.reactive import ReactiveDispatcher
    from kntgraph.runner.reactive_extensions import WorldProjection
    from kntgraph.security.principal import Principal


DEFAULT_ROLE_EVENT_TYPE = "role.assigned"


def _validate_non_empty(value: str, field_name: str) -> None:
    """Reject empty or whitespace-only identifiers."""
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def _validate_unique_non_empty(values: tuple[str, ...], field_name: str) -> None:
    """Reject empty/whitespace strings and duplicates in a string tuple."""
    seen: set[str] = set()
    for value in values:
        if not value or not value.strip():
            raise ValueError(f"{field_name} must not contain empty values.")
        if value in seen:
            raise ValueError(f"{field_name} contains duplicate entry {value!r}.")
        seen.add(value)


def _validate_allowed_tools(allowed_tools: tuple[str, ...]) -> None:
    """Reject blank or duplicate tool names in ``RoleSpec.allowed_tools``."""
    _validate_unique_non_empty(allowed_tools, "RoleSpec.allowed_tools")


@dataclass(frozen=True, slots=True)
class AgentInterface:
    """Declarative boundary between an agent and its environment (ADR-090).

    Follows the Ports & Adapters boundary: declares *what* enters and
    leaves the agent without naming transport protocols or adapter
    implementations (HTTP routes, webhooks, message brokers). Outbound
    tool capabilities live in ``RoleSpec.allowed_tools``.

    Attributes:
        inbound_intents: Intent/event types ingested from external
            driving adapters (HTTP gateway, messaging, schedulers).
        inbound_events: Domain event types produced by other agents or
            bounded contexts that this agent reacts to.
        outbound_events: Domain event types emitted by this agent.
        terminal_events: Subset of ``outbound_events`` that terminate a
            process or are observed strictly outside the agent fleet.
    """

    inbound_intents: tuple[str, ...] = ()
    inbound_events: tuple[str, ...] = ()
    outbound_events: tuple[str, ...] = ()
    terminal_events: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_unique_non_empty(
            self.inbound_intents, "AgentInterface.inbound_intents"
        )
        _validate_unique_non_empty(self.inbound_events, "AgentInterface.inbound_events")
        _validate_unique_non_empty(
            self.outbound_events, "AgentInterface.outbound_events"
        )
        _validate_unique_non_empty(
            self.terminal_events, "AgentInterface.terminal_events"
        )
        outbound = frozenset(self.outbound_events)
        invalid_terminals = sorted(set(self.terminal_events) - outbound)
        if invalid_terminals:
            raise ValueError(
                "AgentInterface.terminal_events must be a subset of "
                f"outbound_events; unknown: {', '.join(invalid_terminals)}."
            )


def _validate_domain_types(domain_types: tuple[type[DomainComponent], ...]) -> None:
    """Reject the abstract ``DomainComponent`` base and duplicate entries."""
    seen: set[type[DomainComponent]] = set()
    for comp_type in domain_types:
        if comp_type is DomainComponent:
            raise ValueError(
                "AgentDefinition.domain_types must list concrete "
                "DomainComponent subclasses, not the abstract base."
            )
        if comp_type in seen:
            raise ValueError(
                f"AgentDefinition.domain_types contains duplicate entry "
                f"{comp_type.__name__!r}."
            )
        seen.add(comp_type)


def _saga_config_of(saga: WorkflowSagaConcordo | SagaConfig) -> SagaConfig:
    """Return the underlying ``SagaConfig`` of a Concordo or raw config."""
    return saga if isinstance(saga, SagaConfig) else saga.config


def _fsm_config_of(fsm: BusinessFSMConcordo | FSMConfig | None) -> FSMConfig | None:
    """Return the underlying ``FSMConfig`` of a Concordo, raw config, or ``None``."""
    if fsm is None:
        return None
    return fsm if isinstance(fsm, FSMConfig) else fsm.config


def _validate_sagas(sagas: tuple[WorkflowSagaConcordo | SagaConfig, ...]) -> None:
    """Reject duplicate saga config names on one agent."""
    seen: set[str] = set()
    for saga in sagas:
        saga_name = _saga_config_of(saga).name
        if saga_name in seen:
            raise ValueError(
                f"AgentDefinition.sagas contains duplicate saga name {saga_name!r}."
            )
        seen.add(saga_name)


@dataclass(frozen=True, slots=True)
class RoleSpec:
    """The persona and capability policy of an agent.

    The **model** side of the role; ``RoleComponent`` is its ECS
    projection. A spec is static configuration, a component is runtime
    state the event stream can change -- the split ADR-060
    established for ``Role`` to ``RoleComponent``.

    Attributes:
        persona: The role name (e.g. ``"fulfilment"``).
        allowed_tools: The tool names the agent may request. Read by
            gate 2 through the projected component.
    """

    persona: str
    allowed_tools: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty(self.persona, "RoleSpec.persona")
        _validate_allowed_tools(self.allowed_tools)

    def to_component(
        self,
        *,
        instructions: str = "",
        persona: str | None = None,
    ) -> RoleComponent:
        """Convert the spec into its ECS projection.

        The capability policy always comes from the spec: it is static
        configuration, and must not depend on the well-formedness of a
        runtime event.

        Args:
            instructions: The persona instructions the role event carried.
            persona: The runtime-assigned persona, when it differs from
                the declared one.

        Returns:
            The ``RoleComponent`` the framework reads.
        """
        return RoleComponent(
            persona=persona or self.persona,
            instructions=instructions,
            allowed_tools=list(self.allowed_tools),
        )


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Everything the agent is, declared once.

    Attributes:
        name: The agent's stable name. Seeds the derived runtime's
            identifier (``agent:<name>``).
        persona: The persona and capability policy.
        role_event_type: The event type that assigns the role at
            runtime. Defaults to ``"role.assigned"``. The definition
            names the type, not the schema (ADR-088 §3.7).
        fsm: The zero-token governance state machine (a ``BusinessFSMConcordo``
            or raw ``FSMConfig``), if any.
        sagas: The deliberative tool-orchestration workflows
            (``WorkflowSagaConcordo`` or raw ``SagaConfig`` entries).
        domain_types: The concrete ``DomainComponent`` subclasses the
            agent's Specifications read via ``ctx.get_component``.
        extra_systems: Additional ``WorldSystem`` instances appended to
            the derived runtime.
        extra_projections: Additional ``WorldProjection`` instances
            appended to the derived runtime after ``RoleProjection``.
        role_projection_cls: The ``RoleProjection`` class instantiated
            by ``derive_runtime``. Verticals with a custom role event
            payload schema may pass a subclass here (ADR-088 §4).
        interface: Declarative external interface (ports) describing
            inbound intents, inter-agent inbound/outbound events, and
            terminal events (ADR-090).
    """

    name: str
    persona: RoleSpec
    role_event_type: str = DEFAULT_ROLE_EVENT_TYPE
    fsm: BusinessFSMConcordo | FSMConfig | None = None
    sagas: tuple[WorkflowSagaConcordo | SagaConfig, ...] = ()
    domain_types: tuple[type[DomainComponent], ...] = ()
    extra_systems: tuple[WorldSystem, ...] = ()
    extra_projections: tuple[WorldProjection, ...] = ()
    role_projection_cls: type[RoleProjection] = RoleProjection
    interface: AgentInterface = AgentInterface()
    version: str = "1.0"

    def __post_init__(self) -> None:
        _validate_non_empty(self.name, "AgentDefinition.name")
        _validate_non_empty(self.role_event_type, "AgentDefinition.role_event_type")
        _validate_non_empty(self.version, "AgentDefinition.version")
        _validate_domain_types(self.domain_types)
        _validate_sagas(self.sagas)

    def referenced_tools(self) -> frozenset[str]:
        """Return every tool name the agent's components can request.

        Covers saga forward steps (``tool_name``), saga rollback tools
        (``compensate_tool``) and FSM ``on_entry`` targets of the form
        ``tool.<name>.requested`` (ADR-071 §3.4). Human steps whose
        tool name is ``None`` reference no tool.
        """
        tools: set[str] = set()
        for saga in self.sagas:
            for step in _saga_config_of(saga).steps:
                if step.tool_name is not None:
                    tools.add(step.tool_name)
                if step.compensate_tool is not None:
                    tools.add(step.compensate_tool)
        fsm_config = _fsm_config_of(self.fsm)
        if fsm_config is not None:
            for entry_type in fsm_config.on_entry.values():
                tool_name = tool_name_from_entry_event(entry_type)
                if tool_name is not None:
                    tools.add(tool_name)
        return frozenset(tools)

    def missing_allowed_tools(self) -> frozenset[str]:
        """Return referenced tools not declared in ``persona.allowed_tools``.

        An empty set means every tool the agent's components can
        request (saga steps, compensations and FSM ``on_entry``
        targets) is permitted by its role policy.
        """
        return self.referenced_tools() - frozenset(self.persona.allowed_tools)

    def runtime(
        self,
        *,
        agent_id: str | None = None,
        agent_ids: Sequence[str] = (),
        match_persona: bool = False,
        now: Clock | None = None,
    ) -> AgentRuntime:
        """Derive the installable runtime.

        Ephemeral: built at install time and discarded. The runtime
        repeats no field of the definition, so the two cannot disagree.

        An explicit scope is mandatory: ``agent_id``, ``agent_ids``, or
        ``match_persona=True``. An unscoped derivation would write this
        agent's capability policy onto every agent in the dispatcher.

        Args:
            agent_id: Optional agent identifier scoping the derived
                ``RoleProjection`` to one agent instance.
            agent_ids: Additional agent identifiers to scope the derived
                ``RoleProjection`` to.
            match_persona: When ``True``, scope the derived
                ``RoleProjection`` to events matching ``persona.persona``.
            now: Optional clock callable injected into derived FSM and
                Saga systems for deterministic testing.

        Raises:
            ValueError: When no scope is declared.
        """
        return derive_runtime(
            self,
            agent_id=agent_id,
            agent_ids=agent_ids,
            match_persona=match_persona,
            now=now,
        )

    def install(
        self,
        dispatcher: ReactiveDispatcher,
        *,
        principal: Principal | None = None,
        agent_ids: Sequence[str] = (),
        match_persona: bool = False,
    ) -> None:
        """Register the derived systems and projections on the dispatcher.

        The scope is the union of the ``principal``'s agent and
        ``agent_ids``: the derived ``RoleProjection`` is scoped to every
        agent the dispatcher is told to watch, never to the whole fleet.
        Installing with neither a principal nor ``agent_ids`` requires
        ``match_persona=True``.

        Args:
            dispatcher: The dispatcher that owns the runtime.
            principal: Optional credential of a single agent instance.
            agent_ids: Optional additional agent identifiers to track
                and to scope the derived ``RoleProjection`` to.
            match_persona: When ``True``, install as a persona archetype
                for any agent whose role event declares ``persona.persona``.

        Raises:
            ValueError: When no scope is declared.
        """
        tracked: list[str] = []
        if principal is not None:
            tracked.append(principal.agent_id)
        tracked.extend(agent_ids)
        runtime = self.runtime(agent_ids=tuple(tracked), match_persona=match_persona)
        for system in runtime.systems:
            dispatcher.add_system(system)
        for projection in runtime.projections:
            dispatcher.add_projection(projection)
        for agent_id in tracked:
            dispatcher.track_agent(agent_id)


__all__ = ["AgentDefinition", "AgentInterface", "RoleSpec"]

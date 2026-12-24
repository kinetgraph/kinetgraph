# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._definition -- the declarative model of an agent (ADR-088).

``RoleSpec`` carries the persona and the capability policy;
``AgentDefinition`` carries the agent itself.

The definition holds no runtime handle -- no dispatcher, no
credential, no derived state. The runtime is derived from it by
:meth:`AgentDefinition.bundle`.

See ADR-088 §2.2 and §3.4.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from kntgraph.agents._bundle import AgentBundle, derive_bundle
from kntgraph.concordos.fsm import BusinessFSMConcordo
from kntgraph.concordos.saga import WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world.component import DomainComponent

if TYPE_CHECKING:
    from kntgraph.runner.reactive import ReactiveDispatcher
    from kntgraph.security.principal import Principal


DEFAULT_ROLE_EVENT_TYPE = "role.assigned"


def _validate_non_empty(value: str, field_name: str) -> None:
    """Reject empty or whitespace-only identifiers."""
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def _validate_allowed_tools(allowed_tools: tuple[str, ...]) -> None:
    """Reject blank or duplicate tool names in ``RoleSpec.allowed_tools``."""
    seen: set[str] = set()
    for tool in allowed_tools:
        if not tool or not tool.strip():
            raise ValueError(
                "RoleSpec.allowed_tools must not contain empty tool names."
            )
        if tool in seen:
            raise ValueError(
                f"RoleSpec.allowed_tools contains duplicate tool name {tool!r}."
            )
        seen.add(tool)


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


def _validate_sagas(sagas: tuple[WorkflowSagaConcordo, ...]) -> None:
    """Reject duplicate saga config names on one agent."""
    seen: set[str] = set()
    for saga in sagas:
        saga_name = saga.config.name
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
        name: The agent's stable name. Seeds the derived bundle's
            identifier (``agent:<name>``).
        persona: The persona and capability policy.
        role_event_type: The event type that assigns the role at
            runtime. Defaults to ``"role.assigned"``. The definition
            names the type, not the schema (ADR-088 §3.7).
        fsm: The zero-token governance state machine, if any.
        sagas: The deliberative tool-orchestration workflows.
        domain_types: The concrete ``DomainComponent`` subclasses the
            agent's Specifications read via ``ctx.get_component``.
    """

    name: str
    persona: RoleSpec
    role_event_type: str = DEFAULT_ROLE_EVENT_TYPE
    fsm: BusinessFSMConcordo | None = None
    sagas: tuple[WorkflowSagaConcordo, ...] = ()
    domain_types: tuple[type[DomainComponent], ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty(self.name, "AgentDefinition.name")
        _validate_non_empty(self.role_event_type, "AgentDefinition.role_event_type")
        _validate_domain_types(self.domain_types)
        _validate_sagas(self.sagas)

    def referenced_tools(self) -> frozenset[str]:
        """Return every tool name referenced by this agent's sagas.

        Includes both forward step tools (``tool_name``) and rollback
        tools (``compensate_tool``), ignoring human steps whose tool
        name is ``None``.
        """
        tools: set[str] = set()
        for saga in self.sagas:
            for step in saga.config.steps:
                if step.tool_name is not None:
                    tools.add(step.tool_name)
                if step.compensate_tool is not None:
                    tools.add(step.compensate_tool)
        return frozenset(tools)

    def missing_allowed_tools(self) -> frozenset[str]:
        """Return saga tools not declared in ``persona.allowed_tools``.

        An empty set means every tool the agent's sagas can dispatch
        (including compensation tools) is permitted by its role policy.
        """
        return self.referenced_tools() - frozenset(self.persona.allowed_tools)

    def bundle(
        self,
        *,
        agent_id: str | None = None,
        match_persona: bool = False,
    ) -> AgentBundle:
        """Derive the installable runtime.

        Ephemeral: built at install time and discarded. The bundle
        repeats no field of the definition, so the two cannot disagree.

        Args:
            agent_id: Optional agent identifier scoping the derived
                ``RoleProjection`` to one agent instance.
            match_persona: When ``True``, scope the derived
                ``RoleProjection`` to events matching ``persona.persona``.
        """
        return derive_bundle(
            self,
            agent_id=agent_id,
            match_persona=match_persona,
        )

    def install(
        self,
        dispatcher: ReactiveDispatcher,
        *,
        principal: Principal,
    ) -> None:
        """Register the derived systems and projections on the dispatcher.

        The principal is the host's runtime credential; it is never
        stored in the definition (ADR-088 §2.4). Its ``agent_id``
        identifies the agent being installed, so the dispatcher is told
        to watch it and the derived ``RoleProjection`` is scoped to it.

        Args:
            dispatcher: The dispatcher that owns the runtime.
            principal: The credential of the agent being installed.
        """
        bundle = self.bundle(agent_id=principal.agent_id)
        for system in bundle.systems:
            dispatcher.add_system(system)
        for projection in bundle.projections:
            dispatcher.add_projection(projection)
        dispatcher.track_agent(principal.agent_id)


__all__ = ["AgentDefinition", "RoleSpec"]

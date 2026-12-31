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
  - Runtime derivation: asserts ``runtime()`` produces the expected
    name, system count, projection count, and ``RoleProjection`` type.
  - Policy round-trip: asserts the derived ``RoleProjection`` seeds
    ``RoleComponent`` on an in-scope agent and that Gate 2
    (``has_tool_access``) honours ``ToolPolicy.allowed_tools``. The
    projection reads no event, so a projection that fails to seed
    leaves the policy unenforced.
  - Fleet uniqueness: asserts no two ``AgentDefinition`` instances
    collide on ``name`` (and therefore on ``agent:<name>``).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import MISSING, dataclass, fields
from typing import TYPE_CHECKING, cast

from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig
from kntgraph.concordos.saga import SagaConfig, WorkflowSagaConcordo
from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.testing.concordo_harness import (
    ContractViolation,
    FSMContractVerifier,
    SagaContractVerifier,
)
from kntgraph.testing.world_builder import AgentViewBuilder, WorldBuilder, run_system

if TYPE_CHECKING:
    from kntgraph.agents import AgentDefinition, AgentRuntime
    from kntgraph.core.world.component import DataclassInstance, DomainComponent
    from kntgraph.testing._agent_interface_check import ToolProvider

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


def _fsm_concordo_of(definition: AgentDefinition) -> BusinessFSMConcordo | None:
    """The FSM as a Concordo, whether it was declared as one or as a config."""
    if definition.fsm is None:
        return None
    if isinstance(definition.fsm, FSMConfig):
        return BusinessFSMConcordo(config=definition.fsm)
    return definition.fsm


def _saga_concordo_of(
    saga: WorkflowSagaConcordo | SagaConfig,
) -> WorkflowSagaConcordo:
    """The saga as a Concordo, whether it was declared as one or as a config."""
    if isinstance(saga, SagaConfig):
        return WorkflowSagaConcordo(config=saga)
    return saga


def _concordos_of(
    definition: AgentDefinition,
) -> tuple[BusinessFSMConcordo | WorkflowSagaConcordo, ...]:
    """The Concordos the definition declares, as Concordo instances.

    Args:
        definition: The declaration under verification.

    Returns:
        One entry per declared FSM and saga, whatever form it was
        declared in.
    """
    concordos: list[BusinessFSMConcordo | WorkflowSagaConcordo] = []
    for saga in definition.sagas:
        concordos.append(_saga_concordo_of(saga))
    fsm = _fsm_concordo_of(definition)
    if fsm is not None:
        concordos.append(fsm)
    return tuple(concordos)


def _expected_systems(definition: AgentDefinition) -> int:
    """The number of systems ``definition.runtime()`` must derive.

    Counted from the Concordos the definition declares, not from
    arithmetic over saga internals: what a saga installs is the saga's
    business, and a change there must not look like an agent contract
    violation. The count is still independent of how ``derive_runtime``
    aggregates, so a runtime that dropped a Concordo's system is caught.
    """
    concordos = _concordos_of(definition)
    return sum(len(c.systems) for c in concordos) + len(definition.extra_systems)


def _expected_projections(definition: AgentDefinition) -> int:
    """The number of projections ``definition.runtime()`` must derive.

    One per declared Concordo's projections, the role projection, plus
    the extras -- counted from the Concordos for the same reason as
    :func:`_expected_systems`.
    """
    total = len(definition.extra_projections) + 1
    for concordo in _concordos_of(definition):
        total += len(concordo.projections)
    return total


def _inferred_initial_state(definition: AgentDefinition, fsm_cfg: FSMConfig) -> str:
    """The state a fresh agent starts in: the component's own default.

    The runtime reads the state from the component's ``state_field``,
    so its default *is* the initial state. No new declaration is
    needed, and an explicit ``initial_state`` still overrides it.

    Args:
        definition: The declaration under verification.
        fsm_cfg: The FSM whose component holds the state.

    Returns:
        The default value of the FSM's ``state_field``.

    Raises:
        AgentContractViolation: When the component is not a dataclass,
            declares no such field, or the field has no usable default.
    """
    component = fsm_cfg.component_type
    try:
        declared = {
            field.name: field
            for field in fields(cast("type[DataclassInstance]", component))
        }
    except TypeError as exc:
        raise AgentContractViolation(
            f"Agent {definition.name!r}: the initial FSM state cannot be "
            f"inferred because {component.__name__} is not a dataclass; pass "
            f"initial_state explicitly."
        ) from exc

    state_field = declared.get(fsm_cfg.state_field)
    if state_field is None:
        raise AgentContractViolation(
            f"Agent {definition.name!r}: the FSM reads state field "
            f"{fsm_cfg.state_field!r}, which {component.__name__} does not "
            f"declare; pass initial_state explicitly."
        )
    if state_field.default is not MISSING:
        value = state_field.default
    elif state_field.default_factory is not MISSING:
        value = state_field.default_factory()
    else:
        raise AgentContractViolation(
            f"Agent {definition.name!r}: the initial FSM state cannot be "
            f"inferred because {component.__name__}.{fsm_cfg.state_field} has "
            f"no default, so a fresh agent would have no state; give the field "
            f"a default or pass initial_state."
        )
    if not isinstance(value, str):
        raise AgentContractViolation(
            f"Agent {definition.name!r}: the default of "
            f"{component.__name__}.{fsm_cfg.state_field} is {value!r}, which is "
            f"not a state name."
        )
    return value


def _declared_states(definition: AgentDefinition) -> tuple[str, ...]:
    """Every state the agent's FSM declares, as a transition source or target.

    Args:
        definition: The declaration under verification.

    Returns:
        The declared states, sorted. Empty when no FSM is declared.
    """
    fsm_cfg = _fsm_config_of(definition)
    if fsm_cfg is None:
        return ()
    states = set(fsm_cfg.transitions)
    for state_map in fsm_cfg.transitions.values():
        states.update(transition.to for transition in state_map.values())
    return tuple(sorted(states))


def _component_in_state(
    definition: AgentDefinition, fsm_cfg: FSMConfig, state: str
) -> DomainComponent:
    """Build the FSM's domain component in ``state``.

    Args:
        definition: The declaration under verification.
        fsm_cfg: The FSM configuration the component belongs to.
        state: The state to put the component in.

    Returns:
        The component instance.

    Raises:
        AgentContractViolation: When the component cannot be built with
            its defaults plus the state -- a component whose fields have
            no defaults cannot be audited.
    """
    try:
        return fsm_cfg.component_type(**{fsm_cfg.state_field: state})
    except TypeError as exc:
        raise AgentContractViolation(
            f"Agent {definition.name!r}: the consumption audit cannot build "
            f"{fsm_cfg.component_type.__name__} in state {state!r}: {exc}. A "
            "component whose fields have no defaults cannot be audited; give "
            "them defaults."
        ) from exc


def _reacts_to_port(
    runtime: AgentRuntime,
    definition: AgentDefinition,
    agent_id: str,
    port: str,
    state: str | None,
) -> bool:
    """Whether a derived system emits an event caused by ``port``.

    Args:
        runtime: The derived runtime whose systems run.
        definition: The declaration under verification.
        agent_id: The agent the runtime is scoped to.
        port: The declared inbound port to trigger.
        state: The state to put the view's domain component in, or
            ``None`` when no FSM is declared.

    Returns:
        ``True`` when at least one emitted event references the trigger
        through ``causation_id``. A refusal counts: ``fsm.transition_rejected``
        is a reaction. Silence does not.
    """
    builder = AgentViewBuilder(agent_id).with_trigger(port)
    if state is not None:
        fsm_cfg = _fsm_config_of(definition)
        if fsm_cfg is not None:
            builder = builder.with_component(
                _component_in_state(definition, fsm_cfg, state)
            )
    view = builder.build()
    world = WorldBuilder().with_agent(view).build()

    for system in runtime.systems:
        for event in run_system(system, world, correlation=CorrelationContext.new()):
            if str(event.causation_id) == str(view.last_event_id):
                return True
    return False


@dataclass(frozen=True, slots=True)
class AgentContractVerifier:
    """Verifies ADR-088 declarative agent definitions and derived runtimes."""

    @staticmethod
    def verify_definition(
        definition: AgentDefinition,
        *,
        initial_state: str | None = None,
    ) -> None:
        """Verify policy coherence, domain types, and sub-concordo contracts.

        The FSM graph is always verified: when ``initial_state`` is not
        given it is inferred from the component's own default for the
        FSM's ``state_field``, which is where the runtime reads the
        state from.

        Args:
            definition: The declaration under verification.
            initial_state: The FSM's initial state, overriding the
                inferred one.

        Raises:
            AgentContractViolation: On a policy, domain-type, interface
                or initial-state violation.
        """
        missing = definition.missing_allowed_tools()
        if missing:
            missing_list = ", ".join(sorted(missing))
            raise AgentContractViolation(
                f"Agent {definition.name!r} references saga tools not in "
                f"ToolPolicy.allowed_tools: {missing_list}."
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
            FSMContractVerifier.verify_graph(
                fsm_cfg,
                initial_state
                if initial_state is not None
                else _inferred_initial_state(definition, fsm_cfg),
            )

        for saga in definition.sagas:
            SagaContractVerifier.verify_step_configs(_saga_config_of(saga))

        from ._agent_interface_check import verify_local_interface

        verify_local_interface(definition, AgentContractViolation)

    @staticmethod
    def verify_runtime_derivation(
        definition: AgentDefinition, *, agent_id: str = "contract-agent"
    ) -> None:
        """Assert ``definition.runtime()`` derives the expected runtime surface.

        Args:
            definition: The declaration under verification.
            agent_id: The agent identifier the derivation is scoped to.
        """
        runtime = definition.runtime(agent_id=agent_id)
        expected_name = f"agent:{definition.name}"
        if runtime.name != expected_name:
            raise AgentContractViolation(
                f"Expected runtime name {expected_name!r}, got {runtime.name!r}."
            )

        expected_systems = _expected_systems(definition)
        if len(runtime.systems) != expected_systems:
            raise AgentContractViolation(
                f"Agent {definition.name!r} derived {len(runtime.systems)} systems; "
                f"expected {expected_systems}."
            )

        expected_projections = _expected_projections(definition)
        if len(runtime.projections) != expected_projections:
            raise AgentContractViolation(
                f"Agent {definition.name!r} derived {len(runtime.projections)} "
                f"projections; expected {expected_projections}."
            )

        role_projections = [
            p
            for p in runtime.projections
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
        """Assert the derived projection seeds ``ToolPolicy`` through Gate 2.

        The projection reads no event: the policy is static
        configuration, so an in-scope agent must already carry it.
        ``has_tool_access`` is permissive when no role is installed,
        which is exactly what a projection that fails to seed leaves
        behind.

        Args:
            definition: The declaration under verification.
            agent_id: The agent identifier the derivation is scoped to.
        """
        runtime = definition.runtime(agent_id=agent_id)
        role_projection = next(
            (
                p
                for p in runtime.projections
                if isinstance(p, definition.role_projection_cls)
            ),
            None,
        )
        if role_projection is None:
            raise AgentContractViolation(
                f"Agent {definition.name!r} runtime has no "
                f"{definition.role_projection_cls.__name__}."
            )

        world = WorldBuilder().with_agent(AgentViewBuilder(agent_id).build()).build()
        view = role_projection(world, []).get_agent(agent_id)
        role = view.get_component(RoleComponent) if view is not None else None
        if role is None:
            raise AgentContractViolation(
                f"RoleProjection for agent {definition.name!r} did not seed "
                "RoleComponent on an in-scope agent; has_tool_access is "
                "permissive when no role is installed."
            )
        if tuple(role.allowed_tools) != definition.policy.allowed_tools:
            raise AgentContractViolation(
                f"Seeded allowed_tools {tuple(role.allowed_tools)!r} does not "
                f"match ToolPolicy.allowed_tools {definition.policy.allowed_tools!r}."
            )
        for tool in definition.policy.allowed_tools:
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
    def verify_consumption(
        definition: AgentDefinition, *, agent_id: str = "contract-agent"
    ) -> None:
        """Assert every declared inbound port produces a caused reaction.

        The static contract (``verify_definition``) proves a port has a
        consumer; this proves the derived systems actually react when
        the port's event arrives. For each declared port, and for each
        state the agent declares, the runtime's systems run against a
        view whose trigger is that port, and at least one emitted event
        must reference the trigger through ``causation_id``. A refusal
        counts as a reaction; silence does not.

        Args:
            definition: The declaration under verification.
            agent_id: The agent the runtime is scoped to.

        Raises:
            AgentContractViolation: When a declared port produces no
                reaction in any declared state, or when the audit cannot
                build the component a state needs.
        """
        ports = sorted(
            set(definition.interface.inbound_intents)
            | set(definition.interface.inbound_events)
        )
        if not ports:
            return
        runtime = definition.runtime(agent_id=agent_id)
        states: tuple[str | None, ...] = _declared_states(definition) or (None,)
        for port in ports:
            if not any(
                _reacts_to_port(runtime, definition, agent_id, port, state)
                for state in states
            ):
                raise AgentContractViolation(
                    f"Agent {definition.name!r} declares port {port!r} that no "
                    f"derived system reacts to in any declared state: the event "
                    f"would land in the log and the agent would do nothing."
                )

    @staticmethod
    def verify_fleet(
        definitions: Sequence[AgentDefinition],
        *,
        external_events: Collection[str] = (),
    ) -> None:
        """Assert fleet-wide invariants across a collection of agents.

        Checks:
          1. No duplicate ``AgentDefinition.name`` (prevents catalog collision).
          2. Every ``interface.inbound_events`` entry has at least one producing
             agent declaring it in ``interface.outbound_events``, or is declared
             external (ADR-090).
          3. Every non-terminal ``interface.outbound_events`` entry is consumed
             by at least one agent's ``interface.inbound_events``, or is
             declared external (ADR-090).
          4. No inter-agent event cycle exists without a terminal exit (ADR-090).

        A request port (``interface.inbound_intents``) never needs a producer:
        it arrives from a driving adapter outside the fleet.

        Args:
            definitions: The fleet under verification.
            external_events: Event types that cross the fleet boundary through
                a host adapter -- produced or consumed outside the fleet.
                Without them the verifier cannot tell a typo from a
                legitimately external event.
        """
        seen: set[str] = set()
        for definition in definitions:
            if definition.name in seen:
                raise AgentContractViolation(
                    f"Duplicate AgentDefinition name {definition.name!r} in fleet; "
                    f"ConcordoCatalog deduplicates by 'agent:<name>'."
                )
            seen.add(definition.name)

        _verify_fleet_topology(definitions, external_events=frozenset(external_events))

    @staticmethod
    def verify_registered_tools(
        definitions: Sequence[AgentDefinition],
        registered: Collection[str] | ToolProvider,
    ) -> None:
        """Assert every tool in ``allowed_tools`` is registered on the host."""
        from ._agent_interface_check import verify_registered_tools as _verify

        _verify(definitions, registered, AgentContractViolation)

    @staticmethod
    def render_fleet_mermaid(definitions: Sequence[AgentDefinition]) -> str:
        """Render the fleet's event choreography as a Mermaid flowchart (ADR-090)."""
        lines: list[str] = ["flowchart LR"]
        consumers_by_event: dict[str, list[str]] = {}
        for d in definitions:
            for ev in d.interface.inbound_events:
                consumers_by_event.setdefault(ev, []).append(d.name)

        for d in definitions:
            node_id = _mermaid_id(d.name)
            lines.append(f'    {node_id}["{d.name}"]')
            for intent in d.interface.inbound_intents:
                ext_id = _mermaid_id(f"ext_{intent}")
                lines.append(f'    {ext_id}(["external"]) -->|"{intent}"| {node_id}')
            terminals = frozenset(d.interface.terminal_events)
            for ev in d.interface.outbound_events:
                for target in consumers_by_event.get(ev, ()):
                    lines.append(f'    {node_id} -->|"{ev}"| {_mermaid_id(target)}')
                if ev in terminals:
                    term_id = _mermaid_id(f"term_{d.name}_{ev}")
                    lines.append(f'    {node_id} -->|"{ev}"| {term_id}(("terminal"))')
        return "\n".join(lines)


def _mermaid_id(raw: str) -> str:
    """Convert an arbitrary identifier into a Mermaid-safe node id."""
    return "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in raw)


def _check_missing_producers(
    definitions: Sequence[AgentDefinition],
    producers: dict[str, list[str]],
    external_events: frozenset[str],
) -> None:
    """Reject a declared fact port nothing in the fleet produces."""
    for d in definitions:
        for ev in d.interface.inbound_events:
            if ev not in producers and ev not in external_events:
                raise AgentContractViolation(
                    f"Agent {d.name!r} declares inbound_event {ev!r} with no "
                    f"producing agent in fleet and no external declaration "
                    f"(ADR-090)."
                )


def _check_unconsumed_outbound(
    definitions: Sequence[AgentDefinition],
    consumers: dict[str, list[str]],
    external_events: frozenset[str],
) -> None:
    """Reject a non-terminal outbound event nothing in the fleet consumes."""
    for d in definitions:
        terminals = frozenset(d.interface.terminal_events)
        for ev in d.interface.outbound_events:
            if (
                ev not in terminals
                and ev not in consumers
                and ev not in external_events
            ):
                raise AgentContractViolation(
                    f"Agent {d.name!r} emits non-terminal outbound_event {ev!r} "
                    f"with no consuming agent in fleet and no external "
                    f"declaration (ADR-090)."
                )


def _verify_fleet_topology(
    definitions: Sequence[AgentDefinition], *, external_events: frozenset[str]
) -> None:
    """Validate producer/consumer matching and acyclicity of non-terminal loops."""
    producers: dict[str, list[str]] = {}
    consumers: dict[str, list[str]] = {}
    for d in definitions:
        for ev in d.interface.outbound_events:
            producers.setdefault(ev, []).append(d.name)
        for ev in d.interface.inbound_events:
            consumers.setdefault(ev, []).append(d.name)

    _check_missing_producers(definitions, producers, external_events)
    _check_unconsumed_outbound(definitions, consumers, external_events)
    _assert_no_non_terminal_cycles(definitions, consumers)


def _assert_no_non_terminal_cycles(
    definitions: Sequence[AgentDefinition],
    consumers: dict[str, list[str]],
) -> None:
    """Reject event cycles where no participating agent has a terminal exit."""
    adjacency: dict[str, set[str]] = {d.name: set() for d in definitions}
    has_terminal = {d.name: bool(d.interface.terminal_events) for d in definitions}
    for d in definitions:
        for ev in d.interface.outbound_events:
            for target in consumers.get(ev, ()):
                adjacency[d.name].add(target)

    visited: set[str] = set()
    for start in adjacency:
        if start in visited:
            continue
        _dfs_non_terminal_cycle(start, [], adjacency, has_terminal, visited)


def _dfs_non_terminal_cycle(
    node: str,
    stack: list[str],
    adjacency: dict[str, set[str]],
    has_terminal: dict[str, bool],
    visited: set[str],
) -> None:
    """Depth-first search flagging cycles whose members all lack terminal events."""
    if node in stack:
        cycle = stack[stack.index(node) :]
        if not any(has_terminal[member] for member in cycle):
            loop = " -> ".join([*cycle, node])
            raise AgentContractViolation(
                f"Non-terminal event cycle detected in fleet: {loop} (ADR-090)."
            )
        return
    if node in visited:
        return
    stack.append(node)
    for nxt in sorted(adjacency[node]):
        _dfs_non_terminal_cycle(nxt, stack, adjacency, has_terminal, visited)
    stack.pop()
    visited.add(node)

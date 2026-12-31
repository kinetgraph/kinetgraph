# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""kntgraph.testing._consumption_audit -- the consumption audit (ADR-090).

The static contract proves a declared port has a consumer. This proves
the derived systems react when the port's event arrives. The evidence
is the causation chain: the FSM stamps ``causation_id`` with the
trigger's event id, and a saga's ``started`` event carries it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kntgraph.concordos.fsm import FSMConfig
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.testing.world_builder import AgentViewBuilder, WorldBuilder, run_system

if TYPE_CHECKING:
    from kntgraph.agents import AgentDefinition, AgentRuntime
    from kntgraph.concordos.fsm import FSMConfig
    from kntgraph.core.world.component import DomainComponent

__all__ = ["verify_consumption"]


def _fsm_config_of(definition: AgentDefinition) -> FSMConfig | None:
    """The declaration's FSM configuration, or ``None`` when it has none."""
    if definition.fsm is None:
        return None
    if isinstance(definition.fsm, FSMConfig):
        return definition.fsm
    return definition.fsm.config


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
    definition: AgentDefinition,
    fsm_cfg: FSMConfig,
    state: str,
    error_cls: type[Exception],
) -> DomainComponent:
    """Build the FSM's domain component in ``state``.

    Args:
        definition: The declaration under verification.
        fsm_cfg: The FSM configuration the component belongs to.
        state: The state to put the component in.

    Returns:
        The component instance.

    Args:
        error_cls: The violation type to raise.

    Raises:
        Exception: Of ``error_cls``, when the component cannot be built
            with its defaults plus the state -- a component whose fields
            have no defaults cannot be audited.
    """
    try:
        return fsm_cfg.component_type(**{fsm_cfg.state_field: state})
    except TypeError as exc:
        raise error_cls(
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
    error_cls: type[Exception],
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
                _component_in_state(definition, fsm_cfg, state, error_cls)
            )
    view = builder.build()
    world = WorldBuilder().with_agent(view).build()

    for system in runtime.systems:
        for event in run_system(system, world, correlation=CorrelationContext.new()):
            if str(event.causation_id) == str(view.last_event_id):
                return True
    return False


def verify_consumption(
    definition: AgentDefinition,
    *,
    agent_id: str,
    error_cls: type[Exception],
) -> None:
    """Assert every declared inbound port produces a caused reaction.

    Args:
        definition: The declaration under verification.
        agent_id: The agent the runtime is scoped to.
        error_cls: The violation type to raise.

    Raises:
        Exception: Of ``error_cls``, when a declared port produces no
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
            _reacts_to_port(runtime, definition, agent_id, port, state, error_cls)
            for state in states
        ):
            raise error_cls(
                f"Agent {definition.name!r} declares port {port!r} that no "
                f"derived system reacts to in any declared state: the event "
                f"would land in the log and the agent would do nothing."
            )

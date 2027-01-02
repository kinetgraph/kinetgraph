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
    from collections.abc import Iterator

    from kntgraph.agents import AgentDefinition, AgentRuntime
    from kntgraph.core.world.component import DomainComponent
    from kntgraph.core.world.view import AgentView

__all__ = ["verify_consumption"]


def _fsm_config_of(definition: AgentDefinition) -> FSMConfig | None:
    """The declaration's FSM configuration, or ``None`` when it has none."""
    if definition.fsm is None:
        return None
    if isinstance(definition.fsm, FSMConfig):
        return definition.fsm
    return definition.fsm.config


def _declared_states(fsm_cfg: FSMConfig) -> tuple[str, ...]:
    """Every state the FSM declares, as a transition source or target.

    Args:
        fsm_cfg: The FSM's configuration.

    Returns:
        The declared states, sorted. Empty when the FSM declares none.
    """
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


def _probes(
    definition: AgentDefinition,
    agent_id: str,
    port: str,
    fsm_cfg: FSMConfig | None,
    error_cls: type[Exception],
) -> Iterator[AgentView]:
    """The views the audit probes for one port, lazily.

    One view per declared state, so a port that only reacts from a
    particular state is still found; a single state-less view when the
    agent declares no FSM, or when its FSM declares no state. Laziness
    matters: the audit stops at the first reaction, so a state whose
    component cannot be built is only reached when no earlier state
    reacted.

    Args:
        definition: The declaration under verification.
        agent_id: The agent the views belong to.
        port: The declared inbound port that triggers them.
        fsm_cfg: The FSM's configuration, or ``None``.
        error_cls: The violation type to raise.

    Yields:
        The views, in state order.

    Raises:
        Exception: Of ``error_cls``, when a state's component cannot be
            built.
    """
    if fsm_cfg is None:
        yield AgentViewBuilder(agent_id).with_trigger(port).build()
        return
    states = _declared_states(fsm_cfg)
    if not states:
        yield AgentViewBuilder(agent_id).with_trigger(port).build()
        return
    for state in states:
        yield (
            AgentViewBuilder(agent_id)
            .with_trigger(port)
            .with_component(_component_in_state(definition, fsm_cfg, state, error_cls))
            .build()
        )


def _reacts(runtime: AgentRuntime, view: AgentView) -> bool:
    """Whether a derived system emits an event caused by the view's trigger.

    Args:
        runtime: The derived runtime whose systems run.
        view: The probed view; its trigger is the port.

    Returns:
        ``True`` when at least one emitted event references the trigger
        through ``causation_id``. A refusal counts: ``fsm.transition_rejected``
        is a reaction. Silence does not.
    """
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
    fsm_cfg = _fsm_config_of(definition)
    for port in ports:
        if not any(
            _reacts(runtime, view)
            for view in _probes(definition, agent_id, port, fsm_cfg, error_cls)
        ):
            raise error_cls(
                f"Agent {definition.name!r} declares port {port!r} that no "
                f"derived system reacts to in any declared state: the event "
                f"would land in the log and the agent would do nothing."
            )

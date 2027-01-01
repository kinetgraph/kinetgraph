# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""kntgraph.testing._agent_interface_check -- Local interface consistency (ADR-090).

Cross-checks an agent's declared ``AgentInterface`` against its local
FSM transitions, FSM ``on_entry`` events, and Saga ``trigger_event``s
when ``interface`` is populated. An empty ``AgentInterface()`` is
opt-in and passes without requiring explicit event declarations.

The check runs in both directions: every consumer the agent owns must
be declared, and every declared inbound port must have a consumer. A
port nothing consumes is a dead declaration -- the event lands in the
log and the agent silently does nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from kntgraph.concordos.fsm import FSMConfig
from kntgraph.concordos.saga import SagaConfig

if TYPE_CHECKING:
    from kntgraph.agents import AgentDefinition
    from kntgraph.core.system import WorldSystem
    from kntgraph.testing.agent_harness import AgentContractViolation
    from kntgraph.tools.descriptors import ToolDescriptor

__all__ = ["ToolProvider", "verify_local_interface", "verify_registered_tools"]


@runtime_checkable
class ToolProvider(Protocol):
    """Minimal structural surface of ``WorkerManager`` for tool verification."""

    def list_descriptors(self) -> list[ToolDescriptor]:
        raise NotImplementedError


def verify_registered_tools(
    definitions: Sequence[AgentDefinition],
    registered: Collection[str] | ToolProvider,
    violation_cls: type[AgentContractViolation],
) -> None:
    """Assert every tool in ``ToolPolicy.allowed_tools`` is registered."""
    if isinstance(registered, ToolProvider):
        available = frozenset(d.name for d in registered.list_descriptors())
    else:
        available = frozenset(registered)

    for definition in definitions:
        missing = sorted(set(definition.policy.allowed_tools) - available)
        if missing:
            raise violation_cls(
                f"Agent {definition.name!r} allows unregistered tools: "
                f"{', '.join(missing)}."
            )


def _interface_is_populated(definition: AgentDefinition) -> bool:
    iface = definition.interface
    return bool(
        iface.inbound_intents
        or iface.inbound_events
        or iface.outbound_events
        or iface.terminal_events
    )


def _fsm_events(
    definition: AgentDefinition,
) -> tuple[set[str], set[str]]:
    if definition.fsm is None:
        return set(), set()
    fsm_cfg = (
        definition.fsm
        if isinstance(definition.fsm, FSMConfig)
        else definition.fsm.config
    )
    transitions = {ev for state_map in fsm_cfg.transitions.values() for ev in state_map}
    on_entry = set(fsm_cfg.on_entry.values())
    return transitions, on_entry


def _saga_triggers(definition: AgentDefinition) -> set[str]:
    triggers: set[str] = set()
    for saga in definition.sagas:
        cfg = saga if isinstance(saga, SagaConfig) else saga.config
        if cfg.trigger_event is not None:
            triggers.add(cfg.trigger_event)
    return triggers


def _guarded_transitions(definition: AgentDefinition) -> set[str]:
    """The event types the FSM can refuse: a transition carrying a guard.

    A guard is the acceptance decision: when it is not satisfied the FSM
    emits ``fsm.transition_rejected`` instead of moving, which is how a
    request is refused.

    Args:
        definition: The declaration under verification.

    Returns:
        The event types at least one transition guards.
    """
    if definition.fsm is None:
        return set()
    fsm_cfg = (
        definition.fsm
        if isinstance(definition.fsm, FSMConfig)
        else definition.fsm.config
    )
    return {
        event_type
        for state_map in fsm_cfg.transitions.values()
        for event_type, transition in state_map.items()
        if transition.guard is not None
    }


def _check_request_ports_can_be_refused(
    name: str,
    declared_intents: set[str],
    guarded_transitions: set[str],
    system_consumers: set[str],
    violation_cls: type[AgentContractViolation],
) -> None:
    """Reject a request port no consumer can refuse.

    A request is a solicitation: the agent must be able to say no. A
    guarded FSM transition refuses through ``fsm.transition_rejected``,
    and a system that declares the port can emit
    ``intent.validation_failed``. A saga ``trigger_event`` cannot refuse
    -- ``SagaTriggerSystem`` has no guard and no rejection path -- so a
    request routed only to a saga is a command, not a request.

    Args:
        name: The agent's name, for the message.
        declared_intents: The declared request ports.
        guarded_transitions: Event types a transition guards.
        system_consumers: Event types a custom system declares.
        violation_cls: The violation type to raise.
    """
    for port in sorted(declared_intents):
        if port in guarded_transitions or port in system_consumers:
            continue
        raise violation_cls(
            f"Agent {name!r} declares request port {port!r} with no consumer "
            f"that can refuse it: a guarded FSM transition or a system that "
            f"declares the port. A saga trigger cannot refuse (ADR-090)."
        )


def _check_one_kind_per_type(
    name: str,
    declared_intents: set[str],
    declared_events: set[str],
    violation_cls: type[AgentContractViolation],
) -> None:
    """Reject a type declared as both a request and a fact.

    Args:
        name: The agent's name, for the message.
        declared_intents: The declared request ports.
        declared_events: The declared fact ports.
        violation_cls: The violation type to raise.
    """
    both = sorted(declared_intents & declared_events)
    if both:
        raise violation_cls(
            f"Agent {name!r} declares {', '.join(repr(port) for port in both)} "
            f"as both a request and a fact; for a given agent a type is one "
            f"or the other (ADR-090)."
        )


def _check_inbound(
    name: str,
    fsm_transitions: set[str],
    fsm_on_entry: set[str],
    saga_triggers: set[str],
    declared_inbound: set[str],
    violation_cls: type[AgentContractViolation],
) -> None:
    for ev in sorted(fsm_transitions):
        if ev not in declared_inbound:
            raise violation_cls(
                f"Agent {name!r} FSM reacts to {ev!r}, which is not "
                f"declared in interface.inbound_intents or inbound_events (ADR-090)."
            )
    for ev in sorted(saga_triggers):
        if ev not in declared_inbound and ev not in fsm_on_entry:
            raise violation_cls(
                f"Agent {name!r} saga trigger_event {ev!r} is neither "
                f"declared in interface inbound ports nor emitted by local FSM "
                f"on_entry (ADR-090)."
            )


def _check_outbound(
    name: str,
    fsm_on_entry: set[str],
    saga_triggers: set[str],
    declared_outbound: set[str],
    violation_cls: type[AgentContractViolation],
) -> None:
    for ev in sorted(fsm_on_entry):
        if ev.startswith("tool.") or ev in saga_triggers:
            continue
        if ev not in declared_outbound:
            raise violation_cls(
                f"Agent {name!r} FSM on_entry emits {ev!r}, which is "
                f"not declared in interface.outbound_events (ADR-090)."
            )


def _system_consumed_events(system: WorldSystem) -> frozenset[str]:
    """The event types a custom system declares it consumes.

    Duck-typed on purpose (ADR-096 §2.2): a system may expose
    ``consumed_events`` -- a collection of event types -- or
    ``REQUEST_EVENT_TYPE``, the role-system convention. A system that
    declares neither consumes nothing the verifier can see, so it
    cannot satisfy a declared port.

    Args:
        system: One of the definition's ``extra_systems``.

    Returns:
        The event types the system declares.
    """
    events: set[str] = set()
    declared = getattr(system, "consumed_events", ())
    if isinstance(declared, str):
        events.add(declared)
    elif isinstance(declared, Collection):
        events.update(event for event in declared if isinstance(event, str))
    request_event = getattr(system, "REQUEST_EVENT_TYPE", "")
    if isinstance(request_event, str) and request_event:
        events.add(request_event)
    return frozenset(events)


def _system_consumers_of(definition: AgentDefinition) -> set[str]:
    """The event types the definition's custom systems declare.

    Args:
        definition: The declaration under verification.

    Returns:
        The union of every custom system's declared events.
    """
    consumers: set[str] = set()
    for system in definition.extra_systems:
        consumers |= _system_consumed_events(system)
    return consumers


def _check_ports_have_consumers(
    name: str,
    declared_ports: set[str],
    consumers: set[str],
    violation_cls: type[AgentContractViolation],
) -> None:
    """Reject a declared inbound port nothing in the agent consumes.

    Args:
        name: The agent's name, for the message.
        declared_ports: The declared inbound intents and events.
        consumers: The event types the agent's own parts react to.
        violation_cls: The violation type to raise.
    """
    for port in sorted(declared_ports):
        if port not in consumers:
            raise violation_cls(
                f"Agent {name!r} declares inbound port {port!r} that nothing "
                f"consumes: no FSM transition, no saga trigger and no system "
                f"declaring it (ADR-090)."
            )


def verify_local_interface(
    definition: AgentDefinition,
    violation_cls: type[AgentContractViolation],
) -> None:
    """Assert FSM/Saga event hooks align with a populated ``AgentInterface``."""
    if not _interface_is_populated(definition):
        return

    iface = definition.interface
    declared_intents = set(iface.inbound_intents)
    declared_events = set(iface.inbound_events)
    declared_inbound = declared_intents | declared_events
    declared_outbound = set(iface.outbound_events)
    fsm_transitions, fsm_on_entry = _fsm_events(definition)
    saga_triggers = _saga_triggers(definition)

    system_consumers = _system_consumers_of(definition)
    consumers = set(fsm_transitions) | set(saga_triggers) | system_consumers

    _check_one_kind_per_type(
        definition.name, declared_intents, declared_events, violation_cls
    )
    _check_inbound(
        definition.name,
        fsm_transitions,
        fsm_on_entry,
        saga_triggers,
        declared_inbound,
        violation_cls,
    )
    _check_outbound(
        definition.name,
        fsm_on_entry,
        saga_triggers,
        declared_outbound,
        violation_cls,
    )
    _check_ports_have_consumers(
        definition.name, declared_inbound, consumers, violation_cls
    )
    _check_request_ports_can_be_refused(
        definition.name,
        declared_intents,
        _guarded_transitions(definition),
        system_consumers,
        violation_cls,
    )

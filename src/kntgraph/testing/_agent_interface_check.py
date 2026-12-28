# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""kntgraph.testing._agent_interface_check -- Local interface consistency (ADR-090).

Cross-checks an agent's declared ``AgentInterface`` against its local
FSM transitions, FSM ``on_entry`` events, and Saga ``trigger_event``s
when ``interface`` is populated. An empty ``AgentInterface()`` is
opt-in and passes without requiring explicit event declarations.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from kntgraph.concordos.fsm import FSMConfig
from kntgraph.concordos.saga import SagaConfig

if TYPE_CHECKING:
    from kntgraph.agents import AgentDefinition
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
    """Assert every tool in ``RoleSpec.allowed_tools`` is registered."""
    if isinstance(registered, ToolProvider):
        available = frozenset(d.name for d in registered.list_descriptors())
    else:
        available = frozenset(registered)

    for definition in definitions:
        missing = sorted(set(definition.persona.allowed_tools) - available)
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


def verify_local_interface(
    definition: AgentDefinition,
    violation_cls: type[AgentContractViolation],
) -> None:
    """Assert FSM/Saga event hooks align with a populated ``AgentInterface``."""
    if not _interface_is_populated(definition):
        return

    iface = definition.interface
    declared_inbound = set(iface.inbound_intents) | set(iface.inbound_events)
    declared_outbound = set(iface.outbound_events)
    fsm_transitions, fsm_on_entry = _fsm_events(definition)
    saga_triggers = _saga_triggers(definition)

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

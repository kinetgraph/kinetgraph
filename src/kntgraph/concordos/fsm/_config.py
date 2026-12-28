# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
concordos.fsm._config -- BusinessFSM configuration (ADR-069 §3.2).

Declares a finite state machine over a ``DomainComponent``:
the states, the allowed transitions (optionally guarded by a
``Specification``), the on-entry events, and the terminal
states. The FSM itself is pure; the config is the only
input that varies per vertical.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from kntgraph.core.world.component import DomainComponent

if TYPE_CHECKING:
    from kntgraph.concordos.base import Specification

__all__ = ["FSMConfig", "FSMTransition", "tool_name_from_entry_event"]

#: The wire form of an ``on_entry`` target that requests a tool
#: (ADR-036): ``tool.<name>.requested``.
_TOOL_REQUEST_PREFIX = "tool."
_TOOL_REQUEST_SUFFIX = ".requested"


def tool_name_from_entry_event(entry_type: str) -> str | None:
    """The tool an ``on_entry`` target requests, or ``None`` for a domain event.

    An FSM ``on_entry`` target is either a domain event type or a
    ``tool.<name>.requested`` request, which the FSM delegates to the
    canonical ADR-036 builder (ADR-071 §3.4). This is the single
    place that tells the two forms apart, so the FSM system and the
    agent definition's tool derivation cannot disagree.

    ``tool..requested`` and ``tool.requested`` name no tool and
    yield ``None``, like any domain event.
    """
    if not entry_type.startswith(_TOOL_REQUEST_PREFIX):
        return None
    if not entry_type.endswith(_TOOL_REQUEST_SUFFIX):
        return None
    name = entry_type[len(_TOOL_REQUEST_PREFIX) : -len(_TOOL_REQUEST_SUFFIX)]
    return name or None


@dataclass(frozen=True, slots=True)
class FSMTransition:
    """
    A single declared transition.

    ``to``    -- target state.
    ``guard`` -- optional Specification evaluated before
                 allowing the transition. If the guard is
                 not satisfied, ``fsm.transition_rejected``
                 is emitted with reason="guard_failed".
    """

    to: str
    guard: Specification | None = None


@dataclass(frozen=True, slots=True)
class FSMConfig:
    """
    Declares a finite state machine over a DomainComponent.

    ``component_type`` -- the DomainComponent subclass whose
                          ``state_field`` holds the current state.
    ``state_field``    -- attribute name on the component (str).
    ``transitions``    -- dict[from_state, dict[event_type, FSMTransition]]
    ``on_entry``       -- event_type to emit when entering a state
                          (optional; dict[to_state, event_type]).
    ``terminal``       -- states from which no transition is allowed.
    """

    component_type: type[DomainComponent]
    state_field: str
    transitions: Mapping[str, Mapping[str, FSMTransition]]
    on_entry: Mapping[str, str] = field(default_factory=dict)
    terminal: frozenset[str] = field(default_factory=frozenset)
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.component_type is DomainComponent:
            raise ValueError(
                "FSMConfig.component_type must be a concrete "
                "DomainComponent subclass, not the abstract base."
            )
        from kntgraph.concordos.saga._versioning import validate_version

        validate_version(self.version, "FSMConfig.version")

# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""agents._domain_surface -- the declared domain surface, enforced at derivation.

``AgentDefinition.domain_types`` declares which ``DomainComponent``
subclasses the agent's Specifications read (ADR-088 §3.3). The
declaration is enforced where the runtime is derived: an agent whose
surface excludes the component its own FSM governs is refused, instead
of installing and disagreeing with itself.

It is not a read boundary. ``StepContext.get_component`` resolves any
component the view carries, so a Specification may read a class the
agent did not declare.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kntgraph.concordos.fsm import FSMConfig

if TYPE_CHECKING:
    from kntgraph.agents._definition import AgentDefinition

__all__ = ["require_declared_domain_surface"]


def require_declared_domain_surface(definition: AgentDefinition) -> None:
    """Refuse a declared surface that excludes the FSM's component.

    An empty ``domain_types`` declares nothing, and an agent without an
    FSM has no component to reconcile the surface with; both derive.

    Args:
        definition: The declaration being derived.

    Raises:
        ValueError: When the surface is declared and excludes the
            component the agent's FSM governs.
    """
    if not definition.domain_types or definition.fsm is None:
        return
    fsm_config = (
        definition.fsm
        if isinstance(definition.fsm, FSMConfig)
        else definition.fsm.config
    )
    if fsm_config.component_type in definition.domain_types:
        return
    declared = ", ".join(sorted(t.__name__ for t in definition.domain_types))
    raise ValueError(
        f"Agent {definition.name!r} declares domain_types [{declared}] without "
        f"the component its FSM governs "
        f"({fsm_config.component_type.__name__!r}): the declared surface and "
        f"the state machine disagree."
    )

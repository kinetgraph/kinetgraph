# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._runtime -- the installable runtime derived from a definition (ADR-088).

The only place where a definition's parts become live objects. The
runtime repeats no field of the definition, so the two cannot disagree.

Satisfies the ``Concordo`` Protocol (ADR-069 §3.2), so the catalog
path works::

    catalog = ConcordoCatalog(*(d.runtime(agent_ids=ids) for d, ids in fleet))
    catalog.install_all(dispatcher)

The dependency direction is one-way: ``AgentDefinition`` is referred
to only under ``TYPE_CHECKING``, so importing this module from
``_definition`` creates no cycle.

Scope is mandatory
------------------
The derived ``RoleProjection`` writes the definition's capability
policy onto agent views. An unscoped projection would write it onto
every agent in the dispatcher, and the last projection registered
would silently win, so the derivation refuses to run without an
explicit scope: ``agent_id``, ``agent_ids``, or
``match_persona=True``.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig
from kntgraph.concordos.saga import SagaConfig, WorkflowSagaConcordo

if TYPE_CHECKING:
    from kntgraph.agents._definition import AgentDefinition
    from kntgraph.core.clock import Clock
    from kntgraph.core.system import WorldSystem
    from kntgraph.runner.reactive_extensions import WorldProjection


@dataclass(frozen=True, slots=True)
class AgentRuntime:
    """The installable artifact derived from an ``AgentDefinition``.

    Ephemeral: built at install time and discarded. Exists so the
    derivation has a name and satisfies the ``Concordo`` Protocol
    without the definition storing derived state.

    Attributes:
        name: The derived identifier, ``agent:<definition name>``. The
            catalog dedupes by it, so two agents sharing a name would
            collide.
        systems: The ``WorldSystem`` instances to register.
        projections: The ``WorldProjection`` instances to register.
    """

    name: str
    systems: tuple[WorldSystem, ...]
    projections: tuple[WorldProjection, ...]


def derive_runtime(
    definition: AgentDefinition,
    *,
    agent_id: str | None = None,
    agent_ids: Collection[str] = (),
    match_persona: bool = False,
    now: Clock | None = None,
) -> AgentRuntime:
    """Derive the installable runtime from a declaration.

    Args:
        definition: The agent to derive the runtime from.
        agent_id: Optional single agent identifier scoping the derived
            ``RoleProjection`` to one agent instance.
        agent_ids: Additional agent identifiers to scope the derived
            ``RoleProjection`` to.
        match_persona: When ``True``, scope the derived
            ``RoleProjection`` to events matching ``persona.persona``.
        now: Optional clock callable injected into derived FSM and
            Saga systems for deterministic testing.

    Returns:
        The runtime's systems and projections, ready to register.

    Raises:
        ValueError: When no scope is declared -- no ``agent_id``, no
            ``agent_ids``, and not ``match_persona``.
    """
    if agent_id is None and not agent_ids and not match_persona:
        raise ValueError(
            "derive_runtime requires an explicit scope: pass agent_id, "
            "agent_ids, or match_persona=True. An unscoped role projection "
            "would write this agent's tool policy onto every agent in the "
            "dispatcher."
        )

    systems: list[WorldSystem] = []
    projections: list[WorldProjection] = []
    if definition.fsm is not None:
        fsm_concordo = (
            BusinessFSMConcordo(config=definition.fsm, now=now)
            if isinstance(definition.fsm, FSMConfig)
            else definition.fsm
        )
        systems.extend(fsm_concordo.systems)
        projections.extend(fsm_concordo.projections)
    for saga in definition.sagas:
        saga_concordo = (
            WorkflowSagaConcordo(config=saga, now=now)
            if isinstance(saga, SagaConfig)
            else saga
        )
        systems.extend(saga_concordo.systems)
        projections.extend(saga_concordo.projections)
    projections.append(
        definition.role_projection_cls(
            spec=definition.persona,
            event_type=definition.role_event_type,
            agent_id=agent_id,
            agent_ids=agent_ids,
            match_persona=match_persona,
        )
    )
    systems.extend(definition.extra_systems)
    projections.extend(definition.extra_projections)
    return AgentRuntime(
        name=f"agent:{definition.name}",
        systems=tuple(systems),
        projections=tuple(projections),
    )


__all__ = ["AgentRuntime", "derive_runtime"]

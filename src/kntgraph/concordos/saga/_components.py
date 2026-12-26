# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
concordos.saga._components -- WorkflowSaga ECS component (ADR-069 §4.4).

``SagaProgressComponent`` is the saga execution state. The
*execution* fields (saga_id, current_step, direction,
started_at) are written by saga events; the *history* fields
(step_states, step_results, compensate_stack) are derived
from the EventLog and carried as a cache for system reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from kntgraph.core.world.component import DomainComponent, restore_with_defaults

if TYPE_CHECKING:
    from kntgraph.core._typing import JsonValue

__all__ = ["SagaProgressComponent"]


@dataclass(frozen=True, slots=True)
class SagaProgressComponent(DomainComponent):
    """
    C-02: WorkflowSaga -- saga execution state.

    Source of truth for the *execution* fields
    (``saga_id``, ``saga_name``, ``current_step``,
    ``direction``, ``started_at``). These are written when
    the corresponding ``saga.<name>.started`` /
    ``saga.<name>.compensating`` / etc. events are appended
    and the saga-system projection materialises the
    component.

    Source of truth for the *history* fields
    (``step_states``, ``step_results``, ``compensate_stack``)
    is the EventLog. The component carries them as a CACHE
    for system reads; a re-fold of the EventLog MUST
    reconstruct them deterministically via the projection
    (ADR-069 §9.2 item 6).

    Tool call state (in-flight, completed, failed) lives in
    ``ToolCallRequest`` / ``ToolCallCompletion`` (ADR-034) and
    is read from the agent's view -- NOT duplicated here.

    The ``Mapping[K, V]`` fields are typed as the read-only
    ``Mapping`` ABC (ADR-079): the framework has no
    ``MappingProxyType`` runtime wrapper. Immutability is
    carried by the surrounding frozen dataclass and the
    never-mutate convention of fold code (each handler
    returns a fresh ``SagaState`` via ``dataclasses.replace``).
    """

    saga_id: str
    saga_name: str
    current_step: str
    direction: str
    # "forward" | "compensating" | "done" | "compensated" |
    # "compensation_failed"
    step_order: tuple[str, ...]  # declared order (immutable)
    step_states: Mapping[str, str]
    # step_name -> "pending" | "skipped" | "in_flight"
    #              "completed" | "failed" | "timed_out"
    #              "compensated" | "compensation_failed"
    step_results: Mapping[str, JsonValue]
    # step_name -> result dict from ToolCallCompletion.result
    compensate_stack: tuple[str, ...]  # LIFO; steps pending compensation
    started_at: datetime
    # ``awaiting_approval_at``: step_name -> timestamp when the
    # saga entered ``awaiting_approval`` for a human step
    # (``tool_name is None``). Used by the per-step approval
    # timeout (ADR-069 §9.2 item 3). Empty when no human step is
    # pending.
    awaiting_approval_at: Mapping[str, datetime] = field(default_factory=dict)
    # ``initial_params``: payload of the ``saga.<name>.started`` event,
    # preserved across ticks so later steps can resolve ``enrich_from``
    # fields from initial saga inputs.
    initial_params: Mapping[str, JsonValue] = field(default_factory=dict)
    # ``definition_version``: version pinned at saga start (ADR-092).
    # ``None`` for legacy events persisted before ADR-092.
    definition_version: str | None = None

    # A checkpoint written before a field was added restores with the
    # field's default instead of leaving the slot unset (ADR-005).
    __setstate__ = restore_with_defaults

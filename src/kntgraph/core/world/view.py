# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
world.view -- The `AgentView` dataclass.

A derived, immutable view of one agent at a tick T.

  - `components` is the dict[slot_name, component_value]
    derived from the agent's last domain event per
    component type. The default projection takes the
    data payload of the last domain event as a
    single 'state' slot.

  - `operational_phase` is the value of the agent's
    last lifecycle event. `operational_at` is the
    timestamp of that event.

  - `domain_phase` is the value of the agent's last
    domain event (the application's "current step"
    concept).

  - `last_event_id` / `last_event_at` are convenience
    pointers used by idempotent projections.

Derived properties (`is_terminated`, `is_running`,
`tool_requests`, `tool_completions`) expose the most
common operational-state checks and typed reads over
the derived tool-call slots.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypeVar

from ..lifecycle import OperationalPhase
from .component import restore_with_defaults
from .components import ToolCallCompletion, ToolCallRequest

if TYPE_CHECKING:
    from ..event.correlation import CorrelationContext

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class AgentView:
    """
    Derived view of an agent at tick T.

    `components` is the dict[slot_name, component_value] derived from
    the agent's last domain event per component type. Application code
    decides the projection (default: take the data payload of the last
    domain event as a single 'state' slot).

    `operational_phase` is the value of the agent's last lifecycle
    event. `operational_at` is the timestamp of that event.

    `domain_phase` is the value of the agent's last domain event (the
    application's "current step" concept).

    `last_event_id` / `last_event_at` are convenience pointers used by
    idempotent projections.

    The `components` mapping is a plain ``dict`` -- the read-only
    contract is enforced by the dataclass being frozen (systems
    cannot reassign ``view.components``). Mutation of the dict's
    contents is not blocked at runtime; the framework treats it
    as a discipline enforced by the project rules.

    Component value type
    --------------------

    ``components`` is a heterogeneous bag: some slots are
    JSON-serialisable payloads (event data, tool args) and
    others are ECS components (``ToolCallRequest``,
    ``ToolCallCompletion`` — frozen dataclasses, not JSON).
    The framework encodes this as ``Mapping[str | type, Any]``
    to avoid either:

      - forcing callers to serialise the ECS components
        just to satisfy ``Mapping[str | type, JsonValue]``
        (which is wrong — components live in-memory, not on
        the wire);
      - introducing a Union per slot, which would force
        callers to dispatch at every read.

    The trade-off is documented in ``AGENTS.md`` §1 and
    in :doc:`ADR-080`: this is the documented **legitimate**
    use of ``Any`` in the framework — **only the value**
    side. The **key** is ``str | type``: a string slot
    name (``"tool_requests"``, ``"tool_completions"``) or
    a typed component class (``ToolCallRequest``,
    ``SessionComponent``, etc.). The historic
    ``Mapping[str, Any]`` exception in skill §1.1 was
    tightened by ADR-080: the ``Any`` in ``type[Any]`` is
    gratuitous and has been dropped.
    """

    agent_id: str
    components: Mapping[str | type, Any] = field(default_factory=dict)
    operational_phase: OperationalPhase = "spawned"
    operational_at: datetime | None = None
    domain_phase: str | None = None
    domain_at: datetime | None = None
    last_event_id: str | None = None
    last_event_at: datetime | None = None
    # The ``producer_principal_id`` of the agent's most recent
    # domain event (ADR-066 §4.1). Populated by the default
    # projection so a system that emits a downstream
    # ``tool.<name>.requested`` can propagate the inbound
    # principal to the WorkerManager's gate-1 ACL check.
    # ``None`` when the last event carried no principal (e.g.
    # events written before v0.16, or hand-built views).
    last_event_principal_id: str | None = None
    # Correlation of the agent's most recent folded event
    # (ADR-037). Populated by the default projection on
    # every event (both lifecycle and domain) so the
    # dispatcher's idle-tick path can resume the audit
    # chain without re-reading the EventLog -- the
    # projection already keeps it in sync with the
    # EventLog, so a checkpoint round-trip preserves the
    # correlation. ``None`` when the agent has no folded
    # events yet (fresh checkpoint).
    last_event_correlation: CorrelationContext | None = None
    # Per-system cursor (ADR-074). Maps the system's name
    # (default: ``type(system).__name__``; override via
    # ``__cursor_key__`` ClassVar) to the ``event_id``
    # of the most recent event the system has processed for
    # this agent. Absent key = the system has never
    # processed an event for this agent (the system must
    # re-derive from the start of the EventLog in that
    # case).
    #
    # Advanced by the dispatcher in
    # ``runner/_systems_runner.py`` after the system emits
    # events; persisted via the WorldCheckpoint (the
    # checkpoint pickles the AgentView).
    #
    # Plain ``dict`` (no ``MappingProxyType``): follows the
    # convention of ``AgentView.components`` (see ADR-036
    # §5 which explicitly removed ``MappingProxyType``
    # because it broke ``World`` pickling and was redundant
    # with ``frozen=True``).
    cursors: Mapping[str, str] = field(default_factory=dict)

    # A checkpoint written before a field was added restores with the
    # field's default instead of leaving the slot unset (ADR-005).
    __setstate__ = restore_with_defaults

    @property
    def is_terminated(self) -> bool:
        return self.operational_phase == "terminated"

    @property
    def is_running(self) -> bool:
        return self.operational_phase == "running"

    @property
    def tool_requests(self) -> Mapping[str, ToolCallRequest]:
        """In-flight and recently-resolved tool requests, keyed by
        ``request_event_id``.

        Reads the ``"tool_requests"`` derived slot (ADR-034). Returns an
        empty mapping when the slot is absent or not a ``Mapping``, and
        skips entries whose key is not a ``str`` or whose value is not a
        :class:`ToolCallRequest`.
        """
        return self._typed_slot("tool_requests", ToolCallRequest)

    @property
    def tool_completions(self) -> Mapping[str, ToolCallCompletion]:
        """Resolved tool completions, keyed by ``request_event_id``.

        Reads the ``"tool_completions"`` derived slot (ADR-034). Returns
        an empty mapping when the slot is absent or not a ``Mapping``,
        and skips entries whose key is not a ``str`` or whose value is
        not a :class:`ToolCallCompletion`.
        """
        return self._typed_slot("tool_completions", ToolCallCompletion)

    def _typed_slot(
        self,
        slot_name: str,
        value_type: type[T],
    ) -> Mapping[str, T]:
        """Read a string-keyed derived slot as ``Mapping[str, T]``.

        Drops non-``str`` keys and values that are not instances of
        ``value_type`` so a tampered view cannot violate the caller's
        static type contract.
        """
        raw = self.components.get(slot_name)
        if not isinstance(raw, Mapping):
            return {}
        return {
            k: v
            for k, v in raw.items()
            if isinstance(k, str) and isinstance(v, value_type)
        }

    def get_component(self, component_type: type[T]) -> T | None:
        """
        The agent's component of the requested type, or ``None``. The
        match is by exact class: a base type never resolves to a subclass.
        """
        # Fast path: check if the type itself is the key (Type Discipline)
        val = self.components.get(component_type)
        if isinstance(val, component_type):
            return val

        # Fallback: search by type if a legacy string key was used
        for comp in self.components.values():
            if type(comp) is component_type:
                return comp

        return None


__all__ = ["AgentView"]

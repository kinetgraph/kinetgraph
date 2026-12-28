# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
concordos.saga._state -- saga progress reconciliation (ADR-069 §9.2 item 6).

The ``SagaProgressComponent`` carries two kinds of fields:

  - *execution* fields (``saga_id``, ``saga_name``,
    ``current_step``, ``direction``, ``started_at``) — written
    by the saga events.
  - *history* fields (``step_states``, ``step_results``,
    ``compensate_stack``) — derived from the EventLog.

This module provides the **reconciliation** that re-derives the
component deterministically from a batch of saga events, so a
re-fold of the EventLog reconstructs the same progress without
relying on an in-memory cache. It is the projection function the
ADR-069 §11.10 resolution names.

The projection is a :class:`WorldProjection` (ADR-069 §11.10):
pure, composed into the dispatcher fold after the base fold and
before the tool overlay. It needs the ``SagaConfig`` to know the
declared ``step_order`` and which steps carry a
``compensate_tool`` (both are config-derived, not event-derived).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from kntgraph.core._typing import JsonValue
from kntgraph.core.clock import utcnow
from kntgraph.core.event import Event
from kntgraph.core.world.view import AgentView
from kntgraph.core.world.world import World

from ._components import SagaProgressComponent
from ._config import SagaConfig
from ._versioning import extract_definition_version, should_fold_saga

__all__ = ["SagaProjection", "reconcile_saga_progress"]


def _saga_event_types(config: SagaConfig) -> frozenset[str]:
    """The set of event types the saga emits (the projection's
    trigger set). The ``saga.<name>.*`` namespace is owned by the
    saga; the projection only reacts to it."""
    name = config.name
    return frozenset(
        {
            f"saga.{name}.started",
            f"saga.{name}.step_started",
            f"saga.{name}.step_completed",
            f"saga.{name}.step_failed",
            f"saga.{name}.compensating",
            f"saga.{name}.completed",
            f"saga.{name}.compensated",
            f"saga.{name}.dlq",
            f"saga.{name}.timed_out",
            f"saga.{name}.compensation_failed",
        }
    )


@dataclass(frozen=True, slots=True)
class SagaState:
    """The mutable accumulator inside the saga fold.

    Per the same pattern as :class:`SessionFoldState` in
    :mod:`kntgraph.core.world._fold_state`: replacing the
    previous bare ``dict[str, Any]`` with a frozen
    dataclass restores field-level types the audit
    recommended. The fold's per-event handlers return
    *new* :class:`SagaState` instances via :func:`dataclasses.replace`
    (the dataclass is ``frozen``; the same wire shape
    is preserved end-to-end).

    Field semantics:

    - ``saga_id`` — the event_id of the ``started`` event;
      the saga's stable handle. Empty until the first
      handler stamps it.
    - ``saga_name`` — the saga's logical name (carried
      from the config; constant for the fold's lifetime).
    - ``current_step`` — the in-flight step name (empty
      before the first ``step_started`` and during
      compensation).
    - ``direction`` — ``"forward"`` during normal execution,
      ``"compensating"`` during rollback, ``"done"`` after
      completion, ``"compensation_failed"`` after a
      failed compensation (which routes the saga to the
      DLQ).
    - ``step_states`` — ``step_name -> step_state`` map
      (``"in_flight"`` / ``"awaiting_approval"`` /
      ``"completed"`` / ``"failed"`` /
      ``"compensating_started"`` / ``"compensated"``).
    - ``step_results`` — ``step_name -> result`` map
      (step-specific opaque value; the projection does
      not interpret it).
    - ``compensate_stack`` — the stack of step names to
      compensate, in reverse order; pushed on
      ``step_failed``, popped on ``compensated``.
    - ``started_at`` — the event timestamp of the
      ``started`` event (used by the saga-deadline
      timeout).
    - ``awaiting_approval_at`` —
      ``step_name -> timestamp`` map for human-step
      stalls (the per-step approval timeout uses it).
    """

    saga_id: str = ""
    saga_name: str = ""
    current_step: str = ""
    direction: str = "forward"
    step_states: dict[str, str] = field(default_factory=dict)
    step_results: dict[str, JsonValue] = field(default_factory=dict)
    compensate_stack: list[str] = field(default_factory=list)
    started_at: datetime | None = None
    awaiting_approval_at: dict[str, datetime] = field(default_factory=dict)
    initial_params: dict[str, JsonValue] = field(default_factory=dict)
    definition_version: str | None = None


def _init_state(config: SagaConfig) -> SagaState:
    """Initialise the fold's mutable state from the config."""
    return SagaState(saga_name=config.name)


def _on_started(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.started``: begin the saga in ``forward``.

    A ``started`` event always begins a new instance, so the history
    fields reset: an agent carries one ``SagaProgressComponent`` per
    saga, and a finished instance's steps must not leak into the next.
    """
    return replace(
        state,
        saga_id=str(e.data.get("saga_id", state.saga_id)),
        direction="forward",
        started_at=e.timestamp,
        initial_params=dict(e.data),
        definition_version=extract_definition_version(e.data),
        current_step="",
        step_states={},
        step_results={},
        compensate_stack=[],
        awaiting_approval_at={},
    )
    # The first step is not yet dispatched; the SagaSystem
    # dispatches it on the next tick. ``current_step`` stays
    # empty until ``step_started`` lands.


def _on_step_started(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.step_started``: the named step is in flight."""
    step_name = str(e.data.get("step_name", ""))
    if not step_name:
        return state
    new_step_states = dict(state.step_states)
    new_step_states[step_name] = "in_flight"
    new_awaiting = dict(state.awaiting_approval_at)
    # A human step (``tool_name is None``) is not dispatched
    # via a tool; it enters ``awaiting_approval``. Record the
    # timestamp so the per-step approval timeout (ADR-069 §9.2
    # item 3) can detect a stalled approval.
    step_cfg = next((s for s in config.steps if s.name == step_name), None)
    if step_cfg is not None and step_cfg.tool_name is None:
        new_awaiting[step_name] = e.timestamp
    return replace(
        state,
        current_step=step_name,
        step_states=new_step_states,
        awaiting_approval_at=new_awaiting,
    )


def _on_awaiting_approval(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.<step>.awaiting_approval``: a human step is
    waiting for external approval. Record the timestamp."""
    step_name = str(e.data.get("step_name", ""))
    if not step_name:
        return state
    new_step_states = dict(state.step_states)
    new_step_states[step_name] = "awaiting_approval"
    new_awaiting = dict(state.awaiting_approval_at)
    new_awaiting[step_name] = e.timestamp
    return replace(
        state,
        current_step=step_name,
        step_states=new_step_states,
        awaiting_approval_at=new_awaiting,
    )


def _on_step_completed(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.step_completed``: carry the updated
    step_states / step_results (the saga system stamps them on
    the event)."""
    return _apply_step_snapshot(e, state)


def _on_step_failed(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.step_failed``: carry the updated
    step_states / step_results."""
    return _apply_step_snapshot(e, state)


def _apply_step_snapshot(e: Event, state: SagaState) -> SagaState:
    """Merge the ``step_states`` / ``step_results`` snapshots the
    saga system stamps on ``step_completed`` / ``step_failed``."""
    states = e.data.get("step_states")
    new_step_states = (
        dict(states) if isinstance(states, Mapping) else dict(state.step_states)
    )
    results = e.data.get("step_results")
    new_step_results = (
        dict(results) if isinstance(results, Mapping) else dict(state.step_results)
    )
    return replace(
        state,
        step_states=new_step_states,
        step_results=new_step_results,
    )


def _on_compensating(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.compensating``: the saga is rolling back.

    Marks the direction as compensating and seeds the
    ``compensate_stack`` from the config (config-derived:
    only steps with ``compensate_tool`` that completed).
    Per-step ``compensation_started`` events
    (ADR-069 §11.18.2) refine the stack on subsequent
    ticks.
    """
    new_stack = [
        s.name
        for s in reversed(config.steps)
        if s.compensate_tool is not None
        and state.step_states.get(s.name) == "completed"
    ]
    return replace(
        state,
        direction="compensating",
        compensate_stack=new_stack,
    )


def _on_compensation_started(
    e: Event, state: SagaState, config: SagaConfig
) -> SagaState:
    """``saga.<name>.<step>.compensation_started`` (ADR-069 §11.18.2):
    the saga dispatched the compensation tool for ``<step>``.

    This is the durable marker that compensation is in
    flight. The fold projection reads it from the EventLog
    to reconstruct the exact compensated-step list after a
    process crash. A crash between this event and the
    matching ``compensated`` is recovered by re-dispatching
    on the next tick (the ``compensation_started`` is the
    durable signal; the system is idempotent because the
    worker receives the same ``compensate_when`` context
    on replay).
    """
    step_name = str(e.data.get("step_name", ""))
    if not step_name:
        return state
    # Add to the stack (LIFO order — most recent last).
    stack = list(state.compensate_stack)
    if step_name not in stack:
        # Insert at the end (will be compensated first in
        # LIFO order; the saga system walks reversed()).
        stack.append(step_name)
    new_step_states = dict(state.step_states)
    new_step_states[step_name] = "compensating_started"
    return replace(
        state,
        compensate_stack=stack,
        step_states=new_step_states,
    )


def _on_compensated(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.<step>.compensated`` (ADR-069 §11.18.2):
    the compensation tool for ``<step>`` completed.

    Removes the step from the ``compensate_stack`` (LIFO).
    """
    step_name = str(e.data.get("step_name", ""))
    if not step_name:
        return state
    stack = list(state.compensate_stack)
    if step_name in stack:
        stack.remove(step_name)
    new_step_states = dict(state.step_states)
    new_step_states[step_name] = "compensated"
    return replace(
        state,
        compensate_stack=stack,
        step_states=new_step_states,
    )


def _on_completed(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.completed``: the saga finished forward."""
    return replace(state, direction="done")


def _on_saga_compensated(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.compensated``: every pending compensation completed."""
    return replace(state, direction="compensated")


def _on_dlq(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.dlq``: compensation could not finish."""
    stuck = e.data.get("stuck_step")
    if not stuck:
        return replace(state, direction="compensation_failed")
    return replace(
        state,
        direction="compensation_failed",
        current_step=str(stuck),
    )


def _on_timed_out(e: Event, state: SagaState, config: SagaConfig) -> SagaState:
    """``saga.<name>.timed_out``: the saga exceeded its deadline."""
    stuck = e.data.get("stuck_at_step")
    if not stuck:
        return state
    return replace(state, current_step=str(stuck))


def _on_compensation_failed(
    e: Event, state: SagaState, config: SagaConfig
) -> SagaState:
    """``saga.<name>.compensation_failed``: a compensation tool
    failed; the saga routes to the DLQ."""
    stuck = e.data.get("stuck_step")
    if not stuck:
        return replace(state, direction="compensation_failed")
    return replace(
        state,
        direction="compensation_failed",
        current_step=str(stuck),
    )


_HANDLERS: dict[str, Callable[[Event, SagaState, SagaConfig], SagaState]] = {
    "started": _on_started,
    "step_started": _on_step_started,
    "step_completed": _on_step_completed,
    "step_failed": _on_step_failed,
    "compensating": _on_compensating,
    "completed": _on_completed,
    "compensated": _on_saga_compensated,
    "dlq": _on_dlq,
    "timed_out": _on_timed_out,
    "compensation_failed": _on_compensation_failed,
}


def _state_from_base(
    config: SagaConfig, base: SagaProgressComponent | None
) -> SagaState:
    """Initialise ``SagaState`` from ``base`` only when it belongs to ``config``."""
    state = _init_state(config)
    if base is None or base.saga_name != config.name:
        return state
    return SagaState(
        saga_id=base.saga_id,
        saga_name=state.saga_name,
        current_step=base.current_step,
        direction=base.direction,
        step_states=dict(base.step_states),
        step_results=dict(base.step_results),
        compensate_stack=list(base.compensate_stack),
        started_at=base.started_at,
        awaiting_approval_at=dict(base.awaiting_approval_at),
        initial_params=dict(base.initial_params),
        definition_version=base.definition_version,
    )


def _fold_agent(
    config: SagaConfig,
    agent_events: Sequence[Event],
    base: SagaProgressComponent | None,
) -> SagaProgressComponent | None:
    """Fold a batch of saga events into a ``SagaProgressComponent``.

    Returns ``None`` when the batch has no saga event for this
    agent AND the base view has no saga component (the caller
    keeps the base view unchanged — no allocation).
    """
    if not should_fold_saga(config, agent_events, base):
        return None
    state = _state_from_base(config, base)

    prefix = f"saga.{config.name}."
    saw_event = False
    for e in agent_events:
        if not e.event_type.startswith(prefix):
            continue
        suffix = e.event_type[len(prefix) :]
        handler = _HANDLERS.get(suffix)
        if handler is None:
            # Dynamic-suffix events (step name is in the middle):
            # - ``saga.<name>.<step>.awaiting_approval``
            # - ``saga.<name>.<step>.compensation_started``
            #   (ADR-069 §11.18.2)
            # - ``saga.<name>.<step>.compensated``
            #   (ADR-069 §11.18.2)
            if suffix.endswith(".awaiting_approval"):
                handler = _on_awaiting_approval
            elif suffix.endswith(".compensation_started"):
                handler = _on_compensation_started
            elif suffix.endswith(".compensated"):
                handler = _on_compensated
            else:
                continue
        saw_event = True
        # Each handler returns a new SagaState via
        # ``dataclasses.replace``; the fold body chains
        # the results. The state is a frozen dataclass
        # so the chain preserves the typed-field
        # guarantee (the audit's recommendation P4).
        state = handler(e, state, config)

    if not saw_event and base is None:
        return None
    if not state.saga_id:
        return None
    return _build_component(config, state)


def _build_component(config: SagaConfig, state: SagaState) -> SagaProgressComponent:
    """Materialise the ``SagaProgressComponent`` from the fold
    state.

    The history fields (``step_states``, ``step_results``,
    ``awaiting_approval_at``) are typed ``Mapping[K, V]``
    (ADR-079); we pass plain ``dict`` snapshots. The mapping
    is immutable in the structural sense because the surrounding
    dataclass is ``frozen=True`` and the fold pattern never
    mutates.
    """
    return SagaProgressComponent(
        saga_id=state.saga_id,
        saga_name=config.name,
        current_step=state.current_step,
        direction=state.direction,
        step_order=tuple(s.name for s in config.steps),
        step_states=dict(state.step_states),
        step_results=dict(state.step_results),
        compensate_stack=tuple(state.compensate_stack),
        started_at=state.started_at or utcnow(),
        awaiting_approval_at=dict(state.awaiting_approval_at),
        initial_params=dict(state.initial_params),
        definition_version=state.definition_version,
    )


def reconcile_saga_progress(
    config: SagaConfig,
    events: Sequence[Event],
    base_views: Mapping[str, AgentView],
) -> dict[str, AgentView]:
    """Pure fold: saga events → AgentView with the
    ``SagaProgressComponent`` installed on the relevant agents.

    Mirrors ``project_memory`` (ADR-042 §6.1): the returned dict
    mirrors the input (every base view is in the output) and
    overlays the saga component on agents whose events included a
    saga event. Agents with no saga event are passed through
    unchanged (no allocation).
    """
    out: dict[str, AgentView] = dict(base_views)
    for agent_id, view in base_views.items():
        base = view.get_component(SagaProgressComponent)
        agent_events = [e for e in events if e.agent_id == agent_id]
        updated = _fold_agent(config, agent_events, base)
        if updated is None:
            continue
        new_components = dict(view.components)
        new_components[SagaProgressComponent] = updated
        out[agent_id] = replace(view, components=new_components)
    return out


class SagaProjection:
    """A :class:`WorldProjection` that materialises
    ``SagaProgressComponent`` from saga events (ADR-069 §9.2 item 6).

    Composed into the dispatcher fold after the base fold and
    before the tool overlay. Pure: same ``(world, events)`` ⇒ same
    ``World``.
    """

    __slots__ = ("_config",)

    def __init__(self, config: SagaConfig) -> None:
        self._config = config

    def __call__(self, world: World, events: list[Event]) -> World:
        new_views = reconcile_saga_progress(self._config, events, world.views)
        if not new_views:
            return world
        changed: bool = False
        new_storage = world.storage
        for agent_id, projected_view in new_views.items():
            if world.views.get(agent_id) is projected_view:
                continue
            new_storage = new_storage.clone_with_entity(
                agent_id,
                dict(projected_view.components),
            )
            changed = True
        if not changed:
            return world
        return World(tick=world.tick, storage=new_storage, views=new_views)
